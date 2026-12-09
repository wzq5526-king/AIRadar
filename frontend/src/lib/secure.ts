import sodium from 'libsodium-wrappers'
import { apiFetch } from './api'

export interface SecurityChallenge {
  kid: string
  public_key: string
  public_key_fingerprint: string
  challenge_id: string
  expires_at: string
  security_notice: string
}

export interface SecretEnvelope {
  kid: string
  challenge_id: string
  ciphertext: string
}

export async function sealWithChallenge(
  secret: string,
  challenge: SecurityChallenge,
  purpose: 'login' | 'model_config_write',
  method: 'POST' | 'PATCH',
  path: string,
): Promise<SecretEnvelope> {
  await sodium.ready
  const plaintext = new TextEncoder().encode(
    JSON.stringify({
      secret,
      purpose,
      challenge_id: challenge.challenge_id,
      method,
      path,
      client_time: new Date().toISOString(),
    }),
  )
  const publicKey = sodium.from_base64(challenge.public_key, sodium.base64_variants.ORIGINAL)
  const ciphertext = sodium.crypto_box_seal(plaintext, publicKey)
  return {
    kid: challenge.kid,
    challenge_id: challenge.challenge_id,
    ciphertext: sodium.to_base64(ciphertext, sodium.base64_variants.URLSAFE_NO_PADDING),
  }
}

export async function encryptSecret(
  secret: string,
  purpose: 'login' | 'model_config_write',
  method: 'POST' | 'PATCH',
  path: string,
): Promise<SecretEnvelope> {
  const challenge = await apiFetch<SecurityChallenge>('/security/challenges', {
    method: 'POST',
    body: { purpose },
  })
  return sealWithChallenge(secret, challenge, purpose, method, path)
}
