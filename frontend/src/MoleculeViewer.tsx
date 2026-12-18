import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'

type Props = {
  title: string
  xyz: string
  overlayXyz?: string
  onReady?: (viewer: ViewerApi | null) => void
  selectedIndex?: number | null
  onSelectAtom?: (index: number | null) => void
}

type AtomInfo = {
  index: number
  elem: string
}

type ViewerApi = {
  addModel: (d: string, f: string) => void
  setStyle: (sel: object, style: object) => void
  setClickable: (
    sel: object,
    clickable: boolean,
    cb: (atom: { index?: number; serial?: number; elem?: string }) => void,
  ) => void
  zoomTo: () => void
  zoom: (f: number) => void
  render: () => void
  resize: () => void
  clear?: () => void
  getView: () => number[]
  setView: (view: number[], noLink?: boolean) => void
  setViewChangeCallback: (callback: ((view: number[]) => void) | null) => void
  getCanvas?: () => HTMLCanvasElement | null
}

const DEFAULT_STYLE = { stick: { radius: 0.14 }, sphere: { scale: 0.25 } }

function parseAtoms(xyz: string): AtomInfo[] {
  const lines = xyz.split(/\r?\n/)
  const n = parseInt(lines[0]?.trim() ?? '0', 10)
  const atoms: AtomInfo[] = []
  for (let i = 0; i < n; i++) {
    const parts = (lines[i + 2] ?? '').trim().split(/\s+/)
    if (!parts[0]) continue
    atoms.push({ elem: parts[0], index: i + 1 })
  }
  return atoms
}

function highlightAtom(viewer: ViewerApi, index: number | null) {
  viewer.setStyle({ model: 0 }, DEFAULT_STYLE)
  if (index !== null) {
    viewer.setStyle({ model: 0, index }, { stick: { radius: 0.16 }, sphere: { scale: 0.35 }, color: '#5947db' })
  }
  viewer.render()
}

function MoleculeViewer({ title, xyz, overlayXyz, onReady, selectedIndex, onSelectAtom }: Props) {
  const hostRef = useRef<HTMLDivElement>(null)
  const viewerRef = useRef<ViewerApi | null>(null)
  const viewerId = useId().replace(/:/g, '')
  const [localIndex, setLocalIndex] = useState<number | null>(null)
  const atomIndex = selectedIndex === undefined ? localIndex : selectedIndex
  const selected = atomIndex === null ? null : parseAtoms(xyz)[atomIndex]
  const selection = useRef(atomIndex)
  const selectAtom = useRef(onSelectAtom ?? setLocalIndex)

  useLayoutEffect(() => {
    selectAtom.current = onSelectAtom ?? setLocalIndex
  }, [onSelectAtom])

  useLayoutEffect(() => {
    selection.current = atomIndex
    if (viewerRef.current) highlightAtom(viewerRef.current, atomIndex)
  }, [atomIndex])

  useEffect(() => {
    const el = hostRef.current
    if (!el || !xyz) return
    const lifecycle = new AbortController()
    setLocalIndex(null)

    ;(async () => {
      const mod = (await import('3dmol/build/3Dmol.js')) as {
        default?: { createViewer: (el: HTMLElement, opts: object) => ViewerApi }
        createViewer?: (el: HTMLElement, opts: object) => ViewerApi
      }
      const $3Dmol = mod.default ?? mod
      if (lifecycle.signal.aborted || !$3Dmol.createViewer) return

      el.innerHTML = ''
      const viewer = $3Dmol.createViewer(el, {
        backgroundColor: '#f5f5ff',
        id: viewerId,
      })
      viewerRef.current = viewer
      viewer.addModel(xyz, 'xyz')
      viewer.setStyle({ model: 0 }, DEFAULT_STYLE)
      if (overlayXyz) {
        viewer.addModel(overlayXyz, 'xyz')
        viewer.setStyle({ model: 1 }, { stick: { radius: 0.1 }, sphere: { scale: 0.2 }, color: '#5947db' })
      }
      viewer.setClickable({ model: 0 }, true, (atom) => {
        const i = typeof atom.index === 'number' ? atom.index : (atom.serial ?? 1) - 1
        selectAtom.current(i)
      })
      viewer.zoomTo()
      highlightAtom(viewer, selection.current)

      const canvas = viewer.getCanvas?.() ?? el.querySelector('canvas')
      canvas?.addEventListener('wheel', (ev) => {
        ev.preventDefault()
        ev.stopImmediatePropagation()
        viewer.zoom(ev.deltaY < 0 ? 1.12 : 0.89)
        viewer.render()
      }, { capture: true, passive: false, signal: lifecycle.signal })

      requestAnimationFrame(() => {
        if (lifecycle.signal.aborted) return
        viewer.resize()
        viewer.zoomTo()
        viewer.render()
        onReady?.(viewer)
      })
    })()

    return () => {
      lifecycle.abort()
      onReady?.(null)
      viewerRef.current?.clear?.()
      viewerRef.current = null
      el.innerHTML = ''
    }

  }, [xyz, overlayXyz, viewerId, onReady])

  function resetView() {
    const viewer = viewerRef.current
    if (!viewer) return
    selectAtom.current(null)
    viewer.zoomTo()
    viewer.render()
  }

  return (
    <div className="viewer-card">
      <div className="viewer-heading">
        <p className="text-sm font-medium">{title}</p>
        <button
          type="button"
          onClick={resetView}
          className="action action-small"
        >
          Сбросить вид
        </button>
      </div>
      <div className="viewer-viewport">
        <div ref={hostRef} className="absolute inset-0 h-full w-full" />
      </div>
      <p className="viewer-caption">
        {selected ? (
          <>
            Атом <span className="font-medium text-ink">{selected.elem}</span> · номер в файле{' '}
            <span className="font-medium text-ink">{selected.index}</span>
          </>
        ) : (
          'Кликните по атому, чтобы увидеть элемент и номер'
        )}
      </p>
    </div>
  )
}

function ViewerPair({ reactant, product, independent, productMapping }: {
  reactant: string
  product: string
  independent: boolean
  productMapping?: readonly number[]
}) {
  const pair = useRef<[ViewerApi | null, ViewerApi | null]>([null, null])
  const separate = useRef(independent)
  const relaying = useRef(false)
  const [indices, setIndices] = useState<[number | null, number | null]>([null, null])
  const [lastSelected, setLastSelected] = useState<0 | 1>(0)
  const sharedIndex = indices[lastSelected]

  function choose(side: 0 | 1, index: number | null) {
    setLastSelected(side)
    const mappedIndex = side === 1 && index !== null && productMapping
      ? productMapping.indexOf(index)
      : index
    const next = mappedIndex === -1 ? null : mappedIndex
    setIndices(([left, right]) => independent
      ? (side === 0 ? [next, right] : [left, next])
      : [next, next])
  }

  const productIndex = independent ? indices[1] : sharedIndex
  const displayedProductIndex = productIndex === null ? null : productMapping?.[productIndex] ?? productIndex

  const relayView = useCallback((index: 0 | 1, view: number[]) => {
    const other = pair.current[index === 0 ? 1 : 0]
    if (separate.current || relaying.current || !other) return
    relaying.current = true
    try {
      other.setView(view, true)
    } finally {
      relaying.current = false
    }
  }, [])

  useLayoutEffect(() => {
    separate.current = independent
    const [left] = pair.current
    if (!independent && left) relayView(0, left.getView())
  }, [independent, relayView])

  const ready = useCallback((index: 0 | 1, viewer: ViewerApi | null) => {
    pair.current[index]?.setViewChangeCallback(null)
    pair.current[index] = viewer
    viewer?.setViewChangeCallback((view) => relayView(index, view))
    const [left, right] = pair.current
    if (left && right) relayView(0, left.getView())
  }, [relayView])
  const leftReady = useCallback((viewer: ViewerApi | null) => ready(0, viewer), [ready])
  const rightReady = useCallback((viewer: ViewerApi | null) => ready(1, viewer), [ready])
  return (
    <div className="viewer-grid">
      <MoleculeViewer title="Реагент" xyz={reactant} onReady={leftReady} selectedIndex={independent ? indices[0] : sharedIndex} onSelectAtom={(index) => choose(0, index)} />
      <MoleculeViewer title="Продукт" xyz={product} onReady={rightReady} selectedIndex={displayedProductIndex} onSelectAtom={(index) => choose(1, index)} />
    </div>
  )
}

export function MoleculePair({ reactant, product, overlay, independent, productMapping }: {
  reactant: string
  product: string
  overlay: boolean
  independent: boolean
  productMapping?: readonly number[]
}) {
  return overlay
    ? <MoleculeViewer title="Реагент и продукт (фиолетовый)" xyz={reactant} overlayXyz={product} />
    : <ViewerPair reactant={reactant} product={product} independent={independent} productMapping={productMapping} />
}
