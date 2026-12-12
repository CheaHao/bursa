export type Evidence = {
  id: string; run_id: string; page: number; kind: string; text: string;
  bbox: number[] | null; granularity: string; source: string;
  document_sha256: string; document_version: number; rationale?: string;
  regions?: { page: number; bbox: number[] | null }[];
}
export type PageInfo = { page: number; rotation: number; width: number; height: number; status: string; reason: string | null }
export type Extraction = { id: string; backend: string; status: string; element_count: number; artifact_id: string; warnings: string[]; pages: PageInfo[] }
export type Coverage = {
  run: { id: string; status: string; error: string | null; model: string; prompt_version: string } | null;
  total_elements: number; reviewed_elements: number; excluded_elements?: number; pending_evidence_ids: string[];
  complete_first_pass: boolean; screening_ready: boolean; note: string;
  page_gaps: PageInfo[];
  items: { evidence_id: string; classification: string; reason: string }[];
  batches: { id: string; ordinal: number; status: string }[];
  sections: { evidence_id: string; title: string; note_number: string | null; scope: string }[];
}
