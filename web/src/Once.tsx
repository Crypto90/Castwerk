import { useRef, type ReactNode } from 'react'
import { t } from './language'
import { useStore } from './store'
import { Icon, Sheet } from './ui'

/** For what is shown only once and has to be copied: a key, or the link of an invitation. */
export function Once({ title, label, value, done, children, onClose }: { title: string; label: string; value: string; done: string; children: ReactNode; onClose: () => void }) {
  const { say } = useStore()
  const field = useRef<HTMLInputElement>(null)
  // Without https there is no navigator.clipboard.
  const byHand = () => {
    field.current?.select()
    if (document.execCommand('copy')) say(t('Copied'))
    else say(t('This browser does not let Castwerk copy. The text is selected now, copy it by hand.'), true)
  }
  const copy = () => (navigator.clipboard ? navigator.clipboard.writeText(value).then(() => say(t('Copied')), byHand) : byHand())
  return (
    <Sheet title={title} onClose={onClose} footer={<><button className="btn" onClick={copy}><Icon name="copy" size={17} />{t('Copy')}</button><button className="btn main-action" onClick={onClose}>{done}</button></>}>
      <input ref={field} className="input" readOnly aria-label={label} value={value} onFocus={(e) => e.target.select()} />
      {children}
    </Sheet>
  )
}
