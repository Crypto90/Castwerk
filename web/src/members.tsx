import { useState } from 'react'
import { t } from './language'
import { useStore } from './store'
import type { Account, Post, Target } from './types'
import { Badge, Empty, Icon, Status } from './ui'

/** Says who presses the last button for an account, or '' when it is the one who is looking. A window takes a manager, and only
 *  the owner gets one where it is not closed off. The phone belongs to the owner as well. */
export function useFinisher() {
  const store = useStore()
  return ({ account_id, post_type }: Pick<Target, 'account_id' | 'post_type'>, brand: number): string => {
    if (store.me.owner) return ''
    const account = store.account(account_id)
    const method = store.platform(account?.platform ?? '')?.types.find((type) => type.key === post_type)?.method
    if (method === 'phone') return t('The owner finishes this post on the phone.')
    if (method === 'browser' && !store.state.locked) return t('The owner finishes this post.')
    return store.may(account?.brand_id, 'manager') && store.may(brand, 'manager') ? '' : t('A manager of this project finishes this post.')
  }
}

/** Whether this person can connect an account again, and who does it otherwise. */
export function useConnects() {
  const store = useStore()
  return ({ brand_id, platform }: Pick<Account, 'brand_id' | 'platform'>, kind = ''): { mine: boolean; who: string } => {
    const found = store.platform(platform)
    // A story through the phone is the only thing that somebody else connects than the rest of the account.
    const method = found?.types.find((type) => type.key === kind)?.method === 'phone' ? 'phone' : found?.method
    const managers = method === 'token' || (method === 'browser' && !!store.state.locked)
    return {
      mine: store.me.owner || (managers && store.may(brand_id, 'manager')),
      who: managers ? t('A manager of this project has to connect this account again first.') : t('The owner has to connect this account again first.'),
    }
  }
}

/** The state of a post, or of some of its accounts. “Your turn” only stands there for whoever can finish it. */
export function PostStatus({ post, targets = post.targets, value = post.state }: { post: Post; targets?: Target[]; value?: Parameters<typeof Status>[0]['value'] }) {
  const finisher = useFinisher()
  if (value === 'waiting' && targets.filter((target) => target.status === 'waiting').every((target) => finisher(target, post.brand_id))) return <span className="tag">{t('Waiting')}</span>
  return <Status value={value} />
}

/** The project that is suggested: the one of the last post, if they still work in it. */
export function useUsualProject() {
  const { brand, brands } = useStore()
  return brand(Number(localStorage.getItem('brand'))) ?? brands[0]
}

/** What is shown of the projects, 0 is everything. So it is when the chosen one was taken away, or only one is left and there is nothing to choose. */
export function useProjectFilter(first = 0): [number, (brand: number) => void] {
  const { brand, brands } = useStore()
  const [chosen, choose] = useState(first)
  return [brands.length > 1 ? brand(chosen)?.id ?? 0 : 0, choose]
}

/** Where a post goes. The account may belong to a project in which this person is no member, after it has moved there. */
export function AccountBadge({ account_id, size }: { account_id: number; size: number }) {
  const store = useStore()
  const account = store.account(account_id)
  if (account) return <Badge platform={store.platform(account.platform)} size={size} />
  const name = t('An account of another project')
  return <span className="badge" style={{ width: size, height: size, background: 'var(--muted)' }} title={name}><Icon name="people" size={size * 0.6} /><span className="sr">{name}</span></span>
}

/** Not there when nothing can be chosen. With `all`, 0 stands for every project. */
export function ProjectSelect({ value, onChange, all, id, disabled }: { value: number; onChange: (brand: number) => void; all?: boolean; id?: string; disabled?: boolean }) {
  const { brands } = useStore()
  if (brands.length < 2) return null
  return (
    <select id={id} className="input" style={{ width: 'auto', maxWidth: '100%', justifySelf: 'start' }} aria-label={id ? undefined : t('Project')} value={value} disabled={disabled} onChange={(event) => onChange(Number(event.target.value))}>
      {all && <option value={0}>{t('All projects')}</option>}
      {brands.map((brand) => <option key={brand.id} value={brand.id}>{brand.name}</option>)}
    </select>
  )
}

/** For somebody who was invited without a project, or taken out of the last one. */
export const NoProject = () => <Empty title={t('You are not in a project yet')}><p>{t('Ask the owner of this Castwerk to add you to one.')}</p></Empty>
