import { createContext, useContext } from 'react'

/** The model's name in Admin text: "Haiku", or the local model's tag (e.g. qwen3.5:4b). Set from /health
 *  (BURSA_LLM_PROVIDER in the backend's .env); Consumer text says "the AI" instead. */
export const ModelName = createContext('Haiku')
export const useModelName = () => useContext(ModelName)

export type Health = {
  mode: string
  model_calls_enabled: boolean
  provider?: 'haiku' | 'ollama'
  model?: string
  model_label?: string
  gateway_url?: string
  gateway_reachable?: boolean
  /** The gateway has its database: request log, spend, the backend key's budget (off when Docker is not running). */
  gateway_database?: boolean
  gateway_portal_url?: string
  gateway_key?: 'backend' | 'master'
  /** The latest budget alert LiteLLM posted for the backend's key, if any in the last budget period. */
  gateway_alert?: GatewayAlert | null
}

export type GatewayAlert = { event: string; message: string; key_alias: string | null; spend: number | null; max_budget: number | null; received_at: string }

/** /gateway/model-check: whether the selected model answered the gateway's health check. */
export type ModelCheck = { model: string; healthy: boolean; error: string | null; checked_at: string }

export const modelName = (health: Health | null) => health?.provider === 'ollama' && health.model ? health.model : 'Haiku'
