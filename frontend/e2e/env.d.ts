// The e2e suite reads only environment variables from Node; @types/node is not a dependency.
declare const process: { readonly env: Readonly<Record<string, string | undefined>> }

// The one Node function e2e/dbSetup.ts uses (no @types/node in this project).
declare module 'node:child_process' {
  export function execFileSync(
    file: string,
    args: readonly string[],
    options: { readonly cwd: string; readonly input: string; readonly stdio: readonly string[] },
  ): unknown
}

// Node's Buffer, for a mocked binary answer (route.fulfill takes a Buffer, not a Uint8Array).
declare const Buffer: { from(data: string, encoding: 'base64'): never }
