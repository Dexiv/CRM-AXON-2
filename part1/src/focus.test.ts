import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import {focusSoon} from './focus'

let frames:FrameRequestCallback[]
const doc={activeElement:null as HTMLElement|null}
const step=()=>{const f=frames.shift();if(f)f(0)}
const element=()=>({isConnected:true,focus:vi.fn(function(this:HTMLElement){doc.activeElement=this})}) as unknown as HTMLElement
beforeEach(()=>{
 frames=[];doc.activeElement=null
 vi.stubGlobal('document',doc)
 vi.stubGlobal('requestAnimationFrame',(cb:FrameRequestCallback)=>{frames.push(cb);return frames.length})
})
afterEach(()=>vi.unstubAllGlobals())

describe('focus after an asynchronous React commit',()=>{
 it('waits for the ref to mount instead of giving up on the first frame',()=>{
  let ref:HTMLElement|null=null
  focusSoon(()=>ref,4)
  step();expect(doc.activeElement).toBeNull()
  ref=element();step()
  expect(doc.activeElement).toBe(ref)
 })
 it('cancels an obsolete pending focus when a newer request wins',()=>{
  let old:HTMLElement|null=null
  focusSoon(()=>old,4);step()
  old=element();const newer=element()
  focusSoon(()=>newer,4)
  step();step()
  expect(doc.activeElement).toBe(newer)
  expect(old.focus).not.toHaveBeenCalled()
 })
 it('does not keep scheduling animation frames beyond the limit',()=>{
  focusSoon(()=>null,2)
  step();step();step()
  expect(frames).toHaveLength(0)
 })
})
