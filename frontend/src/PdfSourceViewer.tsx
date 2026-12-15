import { useEffect, useRef, useState } from 'react'
import type { PointerEvent } from 'react'
import { getDocument, GlobalWorkerOptions } from 'pdfjs-dist'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import type { Evidence } from './evidence-types'
import { request } from './api'

GlobalWorkerOptions.workerSrc = workerUrl

function rotatePoint(x: number, y: number, rotation: number): [number, number] {
  if (rotation === 90) return [1-y, x]
  if (rotation === 180) return [1-x, 1-y]
  if (rotation === 270) return [y, 1-x]
  return [x, y]
}
function rotateBox(box: number[], rotation: number) {
  const a = rotatePoint(box[0], box[1], rotation), b = rotatePoint(box[2], box[3], rotation)
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])]
}

export function PdfSourceViewer({ assessmentId, evidence, context, canAnnotate, onSaved, goTo, simple = false }: {
  /** Consumer mode: no region selection, and a plain location line. */
  simple?: boolean
  assessmentId: string; evidence: Evidence | null; context: Evidence[];
  canAnnotate: boolean; onSaved: (evidence: Evidence) => void;
  /** Request to show a page without selecting evidence; seq changes on every request. */
  goTo?: { page: number; seq: number };
}) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null)
  const [pageNumber, setPageNumber] = useState(1)
  const [rotation, setRotation] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [error, setError] = useState('')
  const [drawing, setDrawing] = useState(false)
  const [draft, setDraft] = useState<number[] | null>(null)
  const [annotation, setAnnotation] = useState('')
  const [rationale, setRationale] = useState('')
  const [saving, setSaving] = useState(false)
  const [ready, setReady] = useState(false)
  const [width, setWidth] = useState(600)
  const canvas = useRef<HTMLCanvasElement>(null)
  const container = useRef<HTMLDivElement>(null)
  const origin = useRef<[number, number] | null>(null)
  const rendering=useRef<ReturnType<Awaited<ReturnType<PDFDocumentProxy['getPage']>>['render']> | null>(null)
  const evidencePage = useRef(evidence?.page)
  evidencePage.current = evidence?.page

  useEffect(() => {
    setError(''); setPdf(null); setReady(false)
    const loading = getDocument({ url: `/api/assessments/${assessmentId}/document` })
    let disposed = false
    void loading.promise.then(document => { if (!disposed) { setPdf(document); setPageNumber(evidencePage.current || 1) } }).catch(e => { if (!disposed) setError(`PDF viewer: ${e.message}`) })
    return () => { disposed = true; void loading.destroy() }
  }, [assessmentId])

  useEffect(() => {
    if (!evidence) return
    setPageNumber(evidence.page); setDraft(null); setDrawing(false)
  }, [evidence?.id])

  useEffect(() => {
    if (!goTo) return
    setPageNumber(goTo.page); setDraft(null); setDrawing(false)
  }, [goTo?.seq])

  useEffect(() => {
    if (!container.current) return
    const observer = new ResizeObserver(entries => setWidth(Math.max(250, entries[0].contentRect.width)))
    observer.observe(container.current)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!pdf || !canvas.current) return
    let cancelled = false
    let task: ReturnType<Awaited<ReturnType<PDFDocumentProxy['getPage']>>['render']> | null = null
    setReady(false)
    void Promise.resolve(rendering.current?.promise).catch(() => {}).then(() => pdf.getPage(pageNumber)).then(page => {
      if (cancelled || !canvas.current) return
      const base = page.getViewport({ scale: 1, rotation: (page.rotate + rotation) % 360 })
      const viewport = page.getViewport({ scale: width / base.width * zoom, rotation: (page.rotate + rotation) % 360 })
      const target = canvas.current
      target.width = Math.floor(viewport.width); target.height = Math.floor(viewport.height)
      target.style.width = `${viewport.width}px`; target.style.height = `${viewport.height}px`
      task = page.render({ canvas: target, viewport })
      rendering.current=task
      return task.promise.then(() => { if (!cancelled) setReady(true) })
    }).catch(e => { if (!cancelled && e.name !== 'RenderingCancelledException') setError(e.message) })
    return () => { cancelled = true; task?.cancel() }
  }, [pdf, pageNumber, width, zoom, rotation])

  const highlights = [evidence, ...context].filter((item): item is Evidence => !!item).flatMap(item => item.regions ? item.regions.filter(r => r.page === pageNumber && r.bbox).map(r => ({...item,page:r.page,bbox:r.bbox})) : item.page === pageNumber && item.bbox ? [item] : [])
  function boxStyle(box: number[]) {
    const [x0, y0, x1, y1] = rotateBox(box, rotation)
    return { left: `${x0*100}%`, top: `${y0*100}%`, width: `${(x1-x0)*100}%`, height: `${(y1-y0)*100}%` }
  }
  function position(event: PointerEvent<HTMLDivElement>): [number, number] {
    const rect = event.currentTarget.getBoundingClientRect()
    return [Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width)), Math.max(0,Math.min(1,(event.clientY-rect.top)/rect.height))]
  }
  function down(event: PointerEvent<HTMLDivElement>) {
    if (!drawing) return
    origin.current = position(event)
    event.currentTarget.setPointerCapture(event.pointerId)
    setDraft(null)
  }
  function move(event: PointerEvent<HTMLDivElement>) {
    if (!drawing || !origin.current) return
    const p = position(event), a = origin.current
    const box = [Math.min(a[0],p[0]),Math.min(a[1],p[1]),Math.max(a[0],p[0]),Math.max(a[1],p[1])]
    setDraft(rotateBox(box, (360-rotation)%360))
  }
  async function save() {
    if (!draft) return
    setSaving(true); setError('')
    try {
      const saved = await request<Evidence>(`/assessments/${assessmentId}/evidence/manual`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ page: pageNumber, bbox: draft, text: annotation, rationale }) })
      setDraft(null); setAnnotation(''); setRationale(''); setDrawing(false); onSaved(saved)
    } catch (e) { setError((e as Error).message) }
    finally { setSaving(false) }
  }
  return <div className="source-viewer">
    <div className="viewer-toolbar"><label>PDF page<input aria-label="PDF page" type="number" min={1} max={pdf?.numPages || 1} value={pageNumber} onChange={e => setPageNumber(Math.max(1,Math.min(pdf?.numPages || 1,Number(e.target.value)||1)))}/></label><span>of {pdf?.numPages || '…'}</span><button className="secondary" onClick={() => { setRotation((rotation+90)%360); setDraft(null) }}>Rotate 90°</button><label>Zoom<select aria-label="PDF zoom" value={zoom} onChange={e => setZoom(Number(e.target.value))}><option value={.75}>75%</option><option value={1}>Fit width</option><option value={1.25}>125%</option><option value={1.5}>150%</option></select></label></div>
    {error && <p role="alert" className="error">{error}</p>}
    <p className="hint">{evidence && simple ? <>Highlighted on page {evidence.page}{evidence.bbox ? '.' : '. The exact spot is not known, so the whole page is shown.'}</> : evidence ? <>Highlighted on PDF page {evidence.page}{evidence.bbox ? `, at ${evidence.granularity} level (${evidence.source}).` : '. The exact location is not available.'}</> : 'Select any item, page or result to show it here.'}</p>
    <div className="pdf-container" ref={container}><div className="pdf-scroll"><div className={`pdf-sheet ${drawing ? 'drawing' : ''}`} style={{ width: canvas.current?.style.width || '100%' }}>
      <canvas ref={canvas} aria-label="Original PDF page"/>
      <div className="source-overlay" data-testid="source-overlay" onPointerDown={down} onPointerMove={move} onPointerUp={() => { origin.current = null }} style={{ pointerEvents: drawing ? 'auto' : 'none' }}>
        {ready && highlights.map((item, index) => <div key={`${item.id}-${index}`} data-testid={index === 0 ? 'value-highlight' : 'context-highlight'} title={item.text} className={index === 0 ? 'source-box value-box' : 'source-box context-box'} style={boxStyle(item.bbox!)}/>)}
        {draft && <div className="source-box manual-box" style={boxStyle(draft)}/>}
      </div>
    </div></div></div>
    {!simple && <div className="annotation-controls"><button className="secondary" disabled={!canAnnotate || !ready} onClick={() => { setDrawing(!drawing); setDraft(null) }}>{drawing ? 'Cancel selection' : 'Select source region'}</button>{drawing && <span className="hint">Drag on the PDF. Coordinates are saved in the original displayed-page orientation.</span>}</div>}
    {!simple && draft && <div className="manual-form"><label>Selected text (reviewer supplied)<input value={annotation} onChange={e => setAnnotation(e.target.value)} maxLength={2000}/></label><label>Selection rationale<input value={rationale} onChange={e => setRationale(e.target.value)} maxLength={2000}/></label><button disabled={!annotation.trim() || !rationale.trim() || saving} onClick={() => void save()}>Save source selection</button></div>}
  </div>
}
