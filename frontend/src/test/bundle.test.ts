// @vitest-environment node
//
// Proves that a production build contains no development mock (F-70): no module from
// src/mocks/, no mock port, and no synthetic contract number. CI runs this with `npx vitest run`
// in the frontend job; `npm run check:bundle` runs it alone. The build is kept in memory
// (`write: false`), so it does not touch dist/.
import { build, type Rollup } from 'vite'
import { describe, expect, it, vi } from 'vitest'

function outputsOf(result: Awaited<ReturnType<typeof build>>): Rollup.OutputBundle[number][] {
  const list = Array.isArray(result) ? result : [result]
  return list.flatMap((item) => ('output' in item ? item.output : []))
}

describe('production bundle', () => {
  it('contains no mock module and no synthetic data', async () => {
    // Vitest runs with NODE_ENV=test; a real production build has NODE_ENV=production, which is
    // what makes import.meta.env.DEV false and the mock imports dead code.
    vi.stubEnv('NODE_ENV', 'production')
    try {
      const result = await build({
        mode: 'production',
        logLevel: 'silent',
        build: { write: false },
      })
      const outputs = outputsOf(result)
      expect(outputs.length).toBeGreaterThan(0)

      for (const output of outputs) {
        expect(output.fileName).not.toMatch(/mock/i)
        if (output.type === 'chunk') {
          expect(Object.keys(output.modules).filter((id) => id.includes('/src/mocks/'))).toEqual([])
          expect(output.code).not.toContain('SYN-')
          expect(output.code).not.toMatch(/mockAdminPort|mockChatPort|MockSearchClient/)
        } else {
          expect(String(output.source)).not.toContain('SYN-')
        }
      }
    } finally {
      vi.unstubAllEnvs()
    }
  }, 60_000)
})
