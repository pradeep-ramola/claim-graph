/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_CLAIMGRAPH_API_URL?: string;
  readonly VITE_CLAIMGRAPH_TOKEN?: string;
}
interface ImportMeta {
  readonly env: ImportMetaEnv;
}
