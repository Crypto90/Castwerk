import { useState } from 'react'
import { del } from '../api'
import { Dropzone, OlderFiles, pages, Tile, useFiles } from '../Dropzone'
import { fileAddress } from '../installation'
import { t } from '../language'
import { ProjectSelect, useProjectFilter, useUsualProject } from '../members'
import { useOpened } from '../opened'
import { go } from '../route'
import { useStore } from '../store'
import { bytes, seconds, showMoment } from '../time'
import type { Media } from '../types'
import { Empty, Icon, Segmented, Sheet } from '../ui'

export function Library() {
  const store = useStore()
  const [kind, setKind] = useState<'all' | 'image' | 'video' | 'document'>('all')
  const [only, setOnly] = useProjectFilter()
  const usual = useUsualProject()
  const project = store.brand(only) ?? usual // where new files go
  const shown = useFiles(only).filter((item) => kind === 'all' || item.kind === kind)

  /** Of another project, and only here because a post uses it: it cannot be changed or deleted. */
  const theirs = (item: Media) => !store.may(item.brand_id)
  const [open, setOpen] = useOpened<Media>((opened) => (store.gone(opened.id) ? undefined : store.file(opened.id) ?? opened), (opened) => !theirs(opened) && t('“{name}” was removed meanwhile.', { name: opened.name }))
  return (
    <>
      <div className="top">
        <h1>{t('Media')}</h1>
        <ProjectSelect all value={only} onChange={setOnly} />
        <Segmented label={t('Kind')} value={kind} onChange={setKind} options={[['all', t('All')], ['image', t('Images')], ['video', t('Videos')], ['document', 'PDF']]} />
        <button type="button" className="btn main-action" onClick={() => go(`design?brand=${project.id}`)}><Icon name="write" size={17} />{t('Make a picture')}</button>
      </div>
      <Dropzone brand={project.id} />
      {store.brands.length > 1 && <p className="small muted">{t('New files belong to the project {brand}.', { brand: project.name })}</p>}
      {shown.length ? <div className="tiles" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))' }}>{shown.map((item) => <Tile key={item.id} item={item} onClick={() => { store.want([item.id]); setOpen(item) }}>{theirs(item) && <span className="tag mark">{t('Another project')}</span>}</Tile>)}</div>
        : !store.older && <Empty title={t('No files yet')}><p>{store.state.names ? t('Everything you upload is stored in this Castwerk. Everybody in the project can see it and use it in posts.') : t('Everything you upload stays on your own machine and can be used in as many posts as you like.')}</p></Empty>}
      <OlderFiles />
      {open && (
        <Sheet title={open.name} wide={720} onClose={() => setOpen()} footer={
          <>
            {!theirs(open) && <button className="btn quiet danger" onClick={async () => { if (confirm(t('Delete “{name}” for good?', { name: open.name })) && (await store.act(() => del(`/media/${open.id}`), t('File deleted')))) setOpen() }}>{t('Delete')}</button>}
            {theirs(open) ? null : open.design ? <button className="btn" onClick={() => go(`design/${open.id}`)}>{t('Change the picture')}</button>
              : open.kind === 'image' && <button className="btn" onClick={() => go(`design?picture=${open.id}&brand=${open.brand_id ?? project.id}`)}>{t('Put text on it')}</button>}
            <button className="btn main-action" onClick={() => go(`compose?media=${open.id}${theirs(open) || !open.brand_id ? '' : `&brand=${open.brand_id}`}`)}>{t('Use in a new post')}</button>
          </>
        }>
          <div className="frame" style={{ aspectRatio: `${open.width} / ${open.height}`, maxHeight: '56dvh', borderRadius: 10 }}>
            {open.kind === 'video' ? <video src={fileAddress(open.id, 'file')} controls /> : <img src={fileAddress(open.id, open.kind === 'document' ? 'thumb' : 'file')} alt="" />}
          </div>
          {theirs(open) && <p className="note">{t('This file belongs to another project. You see it because a post in your project uses it. You can use it too, but not change or delete it.')}</p>}
          <p className="muted small">
            {open.kind === 'document' ? pages(open) : `${open.width}×${open.height}`}{open.kind === 'video' && `, ${seconds(open.duration)}${open.has_audio ? '' : `, ${t('no sound')}`}`}, {bytes(open.size)}, {t('added {moment}', { moment: showMoment(open.created_at, store.settings.timezone) })}
          </p>
        </Sheet>
      )}
    </>
  )
}
