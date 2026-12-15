// The e2e suite reads only environment variables from Node; @types/node is not a dependency.
declare const process: { readonly env: Readonly<Record<string, string | undefined>> }
