import sodium from 'libsodium-wrappers'
import { beforeAll, describe, expect, it } from 'vitest'
import { sealWithChallenge } from './secure'

beforeAll(async () => {
  await sodium.ready
})

describe('SealedBox envelope', () => {
  it('encrypts secret with purpose, challenge, method and path binding', async () => {
    const keypair = sodium.crypto_box_keypair()
    const challenge = {
      kid: 'test-key-1',
      public_key: sodium.to_base64(keypair.publicKey, sodium.base64_variants.ORIGINAL),
      public_key_fingerprint: 'fingerprint',
      challenge_id: 'challenge-test-id-123456789',
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      security_notice: 'test',
    }
    const envelope = await sealWithChallenge('sk-secret', challenge, 'model_config_write', 'POST', '/api/v1/admin/model-configs')
    const ciphertext = sodium.from_base64(envelope.ciphertext, sodium.base64_variants.URLSAFE_NO_PADDING)
    const plaintext = sodium.crypto_box_seal_open(ciphertext, keypair.publicKey, keypair.privateKey)
    const payload = JSON.parse(new TextDecoder().decode(plaintext))
    expect(payload.secret).toBe('sk-secret')
    expect(payload.purpose).toBe('model_config_write')
    expect(payload.method).toBe('POST')
    expect(payload.path).toBe('/api/v1/admin/model-configs')
    expect(payload.challenge_id).toBe(challenge.challenge_id)
    expect(envelope.ciphertext).not.toContain('sk-secret')
  })
})
