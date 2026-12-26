import type {Tab} from '../shared'

type SymbolId = Tab | 'search' | 'arrow' | 'close' | 'logout' | 'lock' | 'eye' | 'eye-off' | 'pin' | 'enter' | 'layers' | 'chevron'
const strokes: Record<SymbolId,string> = {
  process:'M5 5h5v5H5z M14 14h5v5h-5z M10 7.5h4a2.5 2.5 0 0 1 2.5 2.5v4',
  guest:'M3.5 17.5h17 M5 17.5v-7h14v7 M7 10.5v-4h10v4 M7.5 14h2 M14.5 14h2 M5 17.5v2 M19 17.5v2',
  dialogues:'M4 5.5h13v9H9l-4.5 3v-3H4z M10 17.5h5.5l3.5 2.3v-2.3h1.5V9',
  cases:'M4.5 7.5h15v12h-15z M8.5 7.5v-3h7v3 M5 12h14 M10.5 12v2h3v-2',
  customers:'M15.5 19h-12v-1a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5z M12.5 7.5a3 3 0 1 1-6 0 3 3 0 0 1 6 0 M16 5a3 3 0 0 1 0 5.5 M17.5 13.5a4.2 4.2 0 0 1 3.2 4.1V19',
  inventory:'M3.5 6.5h17v14h-17z M3.5 10.5h17 M7.5 4v5 M16.5 4v5 M7.5 14h3 M14 17h2.5',
  summary:'M4.5 4v15.5H20 M8 15v-4 M12.5 15V6.5 M17 15V9',
  channels:'M4.5 7.5h7 M8.5 4.5l3 3-3 3 M19.5 16.5h-7 M15.5 13.5l-3 3 3 3 M4 15v3 M20 6v3',
  team:'M12 11a3.7 3.7 0 1 0 0-7.4 3.7 3.7 0 0 0 0 7.4 M5 20v-1a7 7 0 0 1 14 0v1z',
  search:'M16 10.5a5.5 5.5 0 1 1-11 0 5.5 5.5 0 0 1 11 0 M15 15l5 5',
  arrow:'M4 12h15 M13 6l6 6-6 6',close:'M6 6l12 12 M18 6 6 18',
  logout:'M10 5H5v14h5 M10 12h10 M16 8l4 4-4 4',lock:'M5.5 10.5h13v9h-13z M8.5 10.5v-3a3.5 3.5 0 0 1 7 0v3',
  eye:'M2 12s4-6.3 10-6.3S22 12 22 12s-4 6.3-10 6.3S2 12 2 12z M14.5 12a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0',
  'eye-off':'M3.5 3.5l17 17 M9.5 6a10 10 0 0 1 2.5-.3C18 5.7 22 12 22 12a18 18 0 0 1-3.2 3.5 M6 7.4A18 18 0 0 0 2 12s4 6.3 10 6.3a11 11 0 0 0 4.3-.9',
  pin:'M18.5 10c0 5-6.5 10.5-6.5 10.5S5.5 15 5.5 10a6.5 6.5 0 0 1 13 0z M14 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
  enter:'M19 5v8a2 2 0 0 1-2 2H5 M9 11l-4 4 4 4',layers:'M3 8l9-4.5L21 8l-9 4.5z M3.5 12l8.5 4.4 8.5-4.4 M3.5 16l8.5 4.4 8.5-4.4',
  chevron:'M8 10l4 4 4-4'
}
export function Glyph({id,size=20}:{id:SymbolId,size?:number}){
 return <svg className="ax-glyph" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={strokes[id]}/></svg>
}

export function Signature(){
 return <div className="ax-signature" aria-label="AXON CRM">
   <svg viewBox="0 0 40 40" width="38" height="38" aria-hidden="true" focusable="false">
     <rect x="1" y="1" width="38" height="38" rx="11" fill="currentColor"/>
     <path d="M8 27 18.5 9.8l4.4 7.2-3 5-1.5-2.6-4.7 7.6zm14.5 0 4.8-8 4.7 8z" fill="#362e29"/>
   </svg><span>AXON<span className="ax-crm">CRM</span></span>
 </div>
}

/** Original schematic landscape: artwork, not a photograph, map or official property logo. */
export function Shoreline(){
 return <svg className="ax-landscape" viewBox="0 0 640 300" preserveAspectRatio="xMidYMax slice" aria-hidden="true" focusable="false">
  <g fill="none" stroke="#d7b994" strokeWidth="1" opacity=".27">
   <path d="M0 65H640 M0 105H640 M0 145H640 M0 185H640 M0 225H640 M80 0V300 M160 0V300 M240 0V300 M320 0V300 M400 0V300 M480 0V300 M560 0V300"/>
  </g>
  <circle cx="477" cy="75" r="26" fill="#e6a14f"/>
  <circle cx="477" cy="75" r="36" fill="none" stroke="#c6a57d" strokeDasharray="2 7"/>
  <path d="m0 160 69-37 38 8 59-37 35 17 35-27 26 11 57-41 29 18 16-6 81 63 33-18 70 40 38-12 54 14v147H0z" fill="#a68e70"/>
  <path d="m0 170 43-19 26-7 34 11 75-37 61 22 47-22 20 7 28-22 63 28 25-6 29 18 57-12 46 27 86-25v167H0z" fill="#716b57"/>
  <path d="m0 187 47-13 44 4 40-9 61 13 78-34 51 22 49-12 41 13 74-22 51 18 34-4 70 17v120H0z" fill="#465950"/>
  <path d="M0 194c106 6 156-15 257-4s175 1 274-6c43-2 79 0 109 2v114H0z" fill="#314e46"/>
  <g fill="none" stroke="#c5b596" opacity=".55" strokeWidth="1.2">
   <path d="M27 210c72 3 118-5 161-4m32 3 66 3m15-6c60 4 100 0 137-3m25 1 96-3 M-8 232c100-12 140 1 211-5m43-1 95 2m24-4 101-6m35 1 67-3 M64 252l55-1m19 5c60-7 133-2 177 0m32-9 67-1m33-9c60 0 118-6 178-4 M27 281c49-8 124-6 162-8m54 5 78-3m36 3c74-8 154-9 232-7"/>
  </g>
 </svg>
}
