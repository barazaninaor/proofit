import { useEffect, useRef, useState } from 'react'
import { request, requestPicture } from './lib'
import { Empty, Failed, href, link, Loading } from './ui'

type Block =
  | { type: 'list'; items: string[] }
  | { type: 'heading' | 'formula' | 'text'; text: string }
  | { type: 'picture'; name: string; width: number; height: number; text: string }
type Picture = Extract<Block, { type: 'picture' }>
interface Topic { id: string; title: string; lessons: string; summary: string; blocks: Block[]; links: { text: string; href: string }[] }
interface Group { title: string; topics: Topic[] }

/** The course and its pictures stay in memory while the site is open. */
let saved: Group[] | null = null
const pictures = new Map<string, Promise<string>>()

const words = (topic: Topic) => [topic.title, topic.summary, ...topic.blocks.map((block) => block.type === 'list' ? block.items.join(' ') : block.text)].join(' ').toLowerCase()

export function KnowledgePage({ query }: { query: string }) {
  const [groups, setGroups] = useState(saved)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [search, setSearch] = useState('')
  useEffect(() => {
    if (saved) return
    let active = true
    request<{ groups: Group[] }>('/api/knowledge')
      .then((answer) => { if (answer.groups.length) saved = answer.groups; if (active) setGroups(answer.groups) })
      .catch((failure: Error) => { if (active) setError(failure.message) })
    return () => { active = false }
  }, [attempt])

  if (error) return <div className="page"><Failed message={error} retry={() => { setError(''); setAttempt(attempt + 1) }} /></div>
  if (!groups) return <div className="page"><Loading text="Opening the course" note="About a minute more if the server was asleep." /></div>
  if (!groups.length) return <div className="page"><Empty title="The course is not loaded yet" message="Run backend/scripts/load_knowledge.py on the home computer." /></div>

  const all = groups.flatMap((group) => group.topics)
  const wanted = new URLSearchParams(query).get('topic')
  const place = all.findIndex((topic) => topic.id === wanted)
  if (place >= 0) return <TopicPage groups={groups} topic={all[place]} before={all[place - 1]} after={all[place + 1]} />

  const terms = search.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = groups.map((group) => ({ ...group, topics: group.topics.filter((topic) => { const text = words(topic); return terms.every((term) => text.includes(term)) }) })).filter((group) => group.topics.length)
  return (
    <div className="page">
      <h1 className="main-title">Knowledge</h1>
      <p className="lead">The swing trading course by topic, with its examples and pictures.</p>
      <input className="topic-search" type="search" placeholder="Search the course" aria-label="Search the course" value={search} onChange={(event) => setSearch(event.target.value)} />
      {!shown.length && <Empty title="Nothing found" message="Try one shorter word, for example gap or volume." />}
      {shown.map((group) => (
        <section key={group.title}>
          <h2 className="group">{group.title}</h2>
          <div className="grid three">
            {group.topics.map((topic) => (
              <a key={topic.id} className="card topic-card" href={link('knowledge', { topic: topic.id })}>
                <h3>{topic.title}</h3><p>{topic.summary}</p><small>{topic.lessons}</small>
              </a>
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}

function TopicPage({ groups, topic, before, after }: { groups: Group[]; topic: Topic; before?: Topic; after?: Topic }) {
  const [large, setLarge] = useState<Picture | null>(null)
  const list = useRef<HTMLElement>(null)
  useEffect(() => {
    const box = list.current, current = box?.querySelector<HTMLElement>('[aria-current]')
    if (box && current) box.scrollTop += current.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 2
  }, [topic.id])
  const to = (id: string) => link('knowledge', { topic: id })
  return (
    <div className="page wide knowledge">
      <aside className="toc" ref={list}>
        <a className="back" href={href('knowledge')}>← All Topics</a>
        <nav aria-label="Topics">
          {groups.map((group) => (
            <div key={group.title}>
              <h2>{group.title}</h2>
              {group.topics.map((item) => <a key={item.id} href={to(item.id)} aria-current={item.id === topic.id ? 'page' : undefined}>{item.title}</a>)}
            </div>
          ))}
        </nav>
      </aside>
      <article className="topic card">
        <h1>{topic.title}</h1>
        <p className="summary">{topic.summary}</p>
        {pairs(topic.blocks).map((block, index) => (
          Array.isArray(block) ? <div className="pictures" key={index}>{block.map((picture) => <CoursePicture key={picture.name} picture={picture} open={() => setLarge({ ...picture })} />)}</div>
            : block.type === 'list' ? <ul key={index}>{block.items.map((item) => <li key={item}>{item}</li>)}</ul>
              : block.type === 'heading' ? <h2 key={index}>{block.text}</h2>
                : block.type === 'formula' ? <div className="formula" key={index}>{block.text}</div>
                  : <p key={index}>{block.text}</p>
        ))}
        {topic.links.length > 0 && <div className="chips start"><span>Try It</span>{topic.links.map((item) => <a key={item.href} href={item.href}>{item.text}</a>)}</div>}
        <p className="sources">{topic.lessons}. Study material, not advice to buy or sell.</p>
        <footer>
          {before ? <a href={to(before.id)}>← {before.title}</a> : <span />}
          {after && <a href={to(after.id)}>{after.title} →</a>}
        </footer>
      </article>
      {large && <Large picture={large} close={() => setLarge(null)} />}
    </div>
  )
}

/** Puts pictures that follow each other into one group, so they can stand side by side. */
function pairs(blocks: Block[]) {
  const result: (Exclude<Block, Picture> | Picture[])[] = []
  for (const block of blocks) {
    const last = result[result.length - 1]
    if (block.type !== 'picture') result.push(block)
    else if (Array.isArray(last)) last.push(block)
    else result.push([block])
  }
  return result
}

function usePicture(name: string, wanted: boolean) {
  const [state, setState] = useState({ url: '', failed: false })
  useEffect(() => {
    if (!wanted) return
    let active = true
    if (!pictures.has(name)) pictures.set(name, requestPicture(`/api/knowledge/pictures/${name}`))
    pictures.get(name)!.then((url) => { if (active) setState({ url, failed: false }) })
      .catch(() => { pictures.delete(name); if (active) setState({ url: '', failed: true }) })
    return () => { active = false }
  }, [name, wanted])
  return state
}

function CoursePicture({ picture, open }: { picture: Picture; open: () => void }) {
  const box = useRef<HTMLElement>(null)
  const [near, setNear] = useState(false)
  useEffect(() => {
    const watcher = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) { setNear(true); watcher.disconnect() } }, { rootMargin: '600px' })
    if (box.current) watcher.observe(box.current)
    return () => watcher.disconnect()
  }, [])
  const { url, failed } = usePicture(picture.name, near)
  return (
    <figure ref={box} className={picture.width / picture.height > 2.2 ? 'broad' : ''}>
      <button onClick={open} aria-label="Enlarge the picture" style={{ aspectRatio: `${picture.width} / ${picture.height}`, maxWidth: Math.min(picture.width * 1.6, (460 * picture.width) / picture.height) }}>
        {url ? <img src={url} alt={picture.text} /> : <span>{failed ? 'The picture did not load' : ''}</span>}
      </button>
      <figcaption>{picture.text}</figcaption>
    </figure>
  )
}

function Large({ picture, close }: { picture: Picture; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { url } = usePicture(picture.name, true)
  // Every click gives a new object, so a picture that was closed with Escape opens again.
  useEffect(() => { dialog.current?.showModal() }, [picture])
  return (
    <dialog ref={dialog} className="large-picture" onClose={close} onClick={close}>
      {url && <img src={url} alt={picture.text} style={{ width: `min(100%, ${picture.width * 2}px, ${(80 * picture.width) / picture.height}vh)` }} />}
      <p>{picture.text}</p>
      <button className="btn small" autoFocus>Close</button>
    </dialog>
  )
}
