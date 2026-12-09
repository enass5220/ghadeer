import { type ReactNode, useEffect } from 'react'
import { t } from '../lib/i18n'

interface Props {
  title: string
  onClose: () => void
  children: ReactNode
  /** Leave the map interactive above the sheet (e.g. to drag the report pin). */
  modeless?: boolean
}

export default function BottomSheet({ title, onClose, children, modeless }: Props) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const sheet = (
    <div
      role="dialog"
      aria-modal={!modeless}
      aria-label={title}
      className="pointer-events-auto w-full rounded-t-3xl bg-white px-5 pt-3 shadow-2xl"
      style={{ paddingBottom: 'max(1.5rem, env(safe-area-inset-bottom))' }}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="mx-auto mb-3 h-1.5 w-12 rounded-full bg-slate-300" />
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-bold text-slate-900">{title}</h2>
        <button onClick={onClose} className="-me-2 p-2 text-2xl leading-none text-slate-500" aria-label={t('close')}>
          ×
        </button>
      </div>
      {children}
    </div>
  )

  return modeless ? (
    <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20">{sheet}</div>
  ) : (
    <div className="absolute inset-0 z-20 flex items-end bg-black/40" onClick={onClose}>
      {sheet}
    </div>
  )
}
