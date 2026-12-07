/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** 'mock' 使用内置样例（仅开发选用）；未设置或其他值均连接同源 /api/v1 */
  readonly VITE_DATA_MODE?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
