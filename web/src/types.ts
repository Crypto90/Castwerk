export type Kind = 'image' | 'video' | 'document'
export type Rule = {
  kinds: Kind[]
  min_count: number
  max_count: number
  max_videos: number
  mixed: boolean
  min_aspect: number
  max_aspect: number
  target_aspect: number
  image_mb: number
  video_mb: number
  min_seconds: number
  max_seconds: number
  still_seconds: number
  /** Every file gets the shape of the first one */
  alike: boolean
}
export type Option = {
  key: string
  label: string
  kind: 'text' | 'textarea' | 'select' | 'switch' | 'tags' | 'answers' | 'picture' | 'place'
  help: string
  default: unknown
  choices: { value: string; label: string }[]
  required: boolean
  max_length: number
  /** How many answers a poll takes */
  min_items: number
  max_items: number
}
export type Method = 'browser' | 'token' | 'phone'
export type Mode = 'auto' | 'assist'
export type PostType = {
  key: string
  label: string
  rule: Rule
  max_text: number
  needs_text: boolean
  needs_link: boolean
  /** Which files take a description for people who cannot see them */
  alt_text: 'image' | 'all' | ''
  options: Option[]
  method: Method
  default_mode: Mode
  note: string
}
export type Platform = {
  key: string
  name: string
  color: string
  method: Method
  types: PostType[]
  risk: 'low' | 'medium' | 'high'
  risk_note: string
  credentials: Option[]
  account_options: Option[]
  setup_help: string
  daily_limit: number
  min_gap_minutes: number
  default_mode: Mode
  /** More pages with a sign-in of their own, in the same browser. Each has a button at the account. */
  sign_ins: { key: string; label: string }[]
}
export type Options = Record<string, unknown>
export type Account = {
  id: number
  brand_id: number
  platform: string
  label: string
  handle: string
  status: 'new' | 'connected' | 'needs_login'
  status_note: string
  options: Options
  checked_at: string | null
  has_secrets: boolean
  window: boolean
  busy: boolean
  /** By the check-up, so it is busy but nothing goes out */
  checking: boolean
}
export type Slot = { weekday: number; time: string }
export type Snippet = { id: number; name: string; text: string }
/** A project, called “brand” in the code and in the API. `phone`: may use the phone from the settings although others work in it. */
export type Brand = { id: number; name: string; color: string; phone: 0 | 1; slots: Slot[]; snippets: Snippet[] }
/** What belongs to one project, for its managers: GET and PUT /brands/{id}/settings */
/** `notify_by`: the owner has entered the address, and only an owner can see it */
export type BrandSettings = { notify_url: string; notify_on: 'problems' | 'all' | 'never'; notify_by: string }
/** A manager connects accounts and opens their windows. An editor writes and plans posts. The owner may do everything. */
export type Role = 'manager' | 'editor'
export type Me = { id: number; name: string; owner: boolean; projects: Record<string, Role> }
export type Person = Me & { invited: boolean; link_open: boolean; seen_at: string | null; created_at: string }
export type Media = {
  id: number
  name: string
  kind: Kind
  mime: string
  width: number
  height: number
  duration: number
  size: number
  has_audio: number
  /** Of a PDF */
  pages: number
  /** Made with the picture editor, which can open it again */
  design: string
  /** The project it belongs to. Another one may use it too, then its members see it but cannot change it. */
  brand_id: number | null
  created_at: string
}
export type TargetStatus =
  | 'draft' | 'queued' | 'running' | 'done' | 'failed' | 'uncertain' | 'waiting' | 'missed' | 'cancelled'
export type Target = {
  id: number
  post_id: number
  account_id: number
  post_type: string
  options: Options
  status: TargetStatus
  due_at: string | null
  attempts: number
  finished_at: string | null
  /** When the last button was pressed */
  committed_at: string | null
  url: string
  error: string
  hint: string
  shot: string
  /** While it is only rehearsed or filled in: the status it goes back to */
  resume: string
}
/** 'live': waits until the stream starts */
export type PostState = 'draft' | 'live' | 'scheduled' | 'running' | 'done' | 'failed' | 'uncertain' | 'waiting' | 'missed' | 'cancelled'
export type Post = {
  id: number
  brand_id: number
  title: string
  text: string
  link: string
  media: number[]
  status: 'draft' | 'live' | 'scheduled'
  on_live: '' | 'once' | 'always'
  state: PostState
  scheduled_at: string | null
  timezone: string
  repeat: string
  repeat_until: string | null
  repeated: number // its follow-up is planned already
  targets: Target[]
  updated_at: string
  /** Who has written it, empty for old posts and for people who are gone */
  made_by: string
}
export type Settings = {
  grace_minutes: number
  timezone: string
  cache_gb: number
  pause: boolean
  checkup: 'never' | 'weekly'
  /** 0 = Monday */
  checkup_day: number
  checkup_time: string
}
export type State = {
  /** true until a password was chosen */
  setup: boolean
  signed_in: boolean
  /** The one this person has chosen, or '' for that of the browser. PUT /me changes it. */
  language: '' | 'en' | 'de'
  /** More than one person can sign in, so the sign-in page has to ask for a name */
  names: boolean
  me?: Me
  /** The windows of the accounts are safe for managers. Without that only the owner may open them. */
  locked?: boolean
  /** Changes with every restore, see installation.ts */
  installation?: string
  version?: string
  browser?: boolean
  sandbox?: boolean | null
  ffmpeg?: boolean
  adb?: boolean
  pause?: boolean
  timezone?: string
}
export type LogLine = { id: number; at: string; level: 'info' | 'warning' | 'error' | 'success'; message: string; shot: string }
export type Check = { account_id: number; post_type: string; errors: string[]; notes: string[] }
export type PhoneState = { address: string; own: boolean; connected: boolean; model: string; android: string; error: string }
export type LiveState = {
  brand_id: number
  twitch: { connected: boolean; login: string; error: string; ready: boolean; code: string; url: string; code_error: string }
  /** How many scripts for OBS were made */
  scripts: number
  live: boolean
  waiting: boolean
  note: string
  title: string
  fired: string
  /** Minutes to wait before posting */
  delay: number
  /** Hours until a start counts as a new stream */
  again: number
  /** A start in OBS only counts once Twitch shows it too */
  confirm: boolean
  /** OBS has reported something at least once */
  heard: boolean
  /** Examples for {title}, {game}, {channel} and {link} */
  sample: Record<string, string>
  posts: number
}
export type ApiKey = { id: number; name: string; ending: string; scope: '' | 'live'; brand_id: number | null; made_by: string | null; created_at: string; used_at: string | null }
