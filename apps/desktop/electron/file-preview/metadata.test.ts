import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { test } from 'vitest'

import { looksBinary, previewFileMetadata, TEXT_PREVIEW_MAX_BYTES } from './metadata'

test('file previews distinguish source whitespace, zero bytes and excessive controls', () => {
  assert.equal(looksBinary(Buffer.from('hello\n\tworld\r')), false)
  assert.equal(looksBinary(new Uint8Array()), false)
  assert.equal(looksBinary(Buffer.from([65, 0, 66])), true)
  assert.equal(looksBinary(Buffer.from([65, 1, 2, 66])), true)
})

test('file preview metadata uses an isolated sample and preserves large/image/missing-file behavior', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'preview-metadata-'))
  const file = path.join(root, 'example')

  try {
    fs.writeFileSync(file, Buffer.from([0, 1, 2]))
    assert.deepEqual(previewFileMetadata(file, 'application/octet-stream'), { binary: true, byteSize: 3, large: false })
    assert.deepEqual(previewFileMetadata(file, 'image/png'), { binary: false, byteSize: 3, large: false })
    fs.truncateSync(file, TEXT_PREVIEW_MAX_BYTES + 1)
    assert.equal(previewFileMetadata(file, 'text/plain').large, true)
    assert.deepEqual(previewFileMetadata(path.join(root, 'missing'), 'text/plain'), {
      binary: false,
      byteSize: 0,
      large: false
    })
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
