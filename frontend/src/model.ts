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
}

export const modelName = (health: Health | null) => health?.provider === 'ollama' && health.model ? health.model : 'Haiku'
