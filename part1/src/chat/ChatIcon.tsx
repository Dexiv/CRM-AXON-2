const PATHS = {
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  external: 'M6 18 18 6M7 6h11v11',
  plus: 'M12 5v14M5 12h14',
  pin: 'M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0ZM14 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z',
  chat: 'M20 13a4 4 0 0 1-4 4H9l-5 4V7a4 4 0 0 1 4-4h8a4 4 0 0 1 4 4Zm-12-5h8m-8 4h5',
  send: 'm4 4 17 8-17 8 3-8Zm3 8h14',
  mountain: 'm2 18 7-11 4 6 3-4 6 9H2Z',
  shield: 'm12 3 8 3v5c0 5-4 8-8 10-4-2-8-5-8-10V6Z M8.5 11.5l2.3 2.3 4.7-5',
  book: 'M12 6c-3-2-6-2-9-1v13c3-1 6-1 9 1 3-2 6-2 9-1V5c-3-1-6-1-9 1Zm0 0v13',
  down: 'm6 9 6 6 6-6',
  retry: 'M4 10a8 8 0 1 1 1 7M4 4v6h6'
}
export function ChatIcon({name, size=18}: {name: keyof typeof PATHS, size?: number}) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d={PATHS[name]}/></svg>
}
