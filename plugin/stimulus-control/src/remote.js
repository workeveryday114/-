import { z } from './zod-mini.js';
export const REMOTE_METHODS = {
  getMemory: [['sessionId','string'],['project','string']],
  exportManifest: [['sessionId','string'],['project','string']],
  remember: [['sessionId','string'],['project','string'],['scope','string'],['text','string'],['kind','string']],
  forget: [['sessionId','string'],['project','string'],['scope','string'],['id','string']],
  pinMemory: [['sessionId','string'],['project','string'],['scope','string'],['id','string'],['pinned','boolean']],
  exportMemory: [['sessionId','string'],['project','string']],
  importMemory: [['sessionId','string'],['project','string'],['data','json']],
  listProjects: [['sessionId','string']],
  createProject: [['sessionId','string'],['name','string'],['brief','string'],['count','number'],['roles','json'],['style','string'],['shotList','string']],
  getState: [['sessionId','string'],['project','string']],
  saveVariables: [['sessionId','string'],['project','string'],['variables','json']],
  approvePilot: [['sessionId','string'],['project','string']],
  decide: [['sessionId','string'],['project','string'],['id','string'],['decision','string'],['reason','string']],
  importExcel: [['sessionId','string'],['filename','string'],['base64','string']],
  createProjectFromExcel: [['sessionId','string'],['name','string'],['brief','string'],['uploadId','string'],['mapping','json'],['sheet','string']],
  audit: [['sessionId','string'],['project','string']],
  setReference: [['sessionId','string'],['project','string'],['filename','string'],['base64','string']],
  generateReference: [['sessionId','string'],['project','string'],['role','string'],['prompt','string'],['count','number']],
  useBuiltinReference: [['sessionId','string'],['project','string']],
  getReferenceImage: [['sessionId','string'],['project','string'],['filename','string']],
  getImage: [['sessionId','string'],['project','string'],['id','string']],
  setProvider: [['sessionId','string'],['baseUrl','string'],['model','string'],['apiKey','string']],
  testProvider: [['sessionId','string'],['baseUrl','string'],['model','string'],['apiKey','string']],
  generate: [['sessionId','string'],['project','string'],['ids','json']],
  deleteProject: [['sessionId','string'],['project','string']],
  checkEnv: [['sessionId','string']],
};
export function remoteDescriptors(codec){
  return Object.entries(REMOTE_METHODS).map(([method,params])=>({
    id:`dsh-stimulus-control#stimulus/${method}`, service:'stimulus', namespace:'stimulus', method,
    invocation:{kind:'direct'},
    parameters:params.map(([name,type])=>({name,wire:name,source:'json',codec:codec(type)})),
    result:codec('json'),
  }));
}
export const manifest={package:'dsh-stimulus-control',face:'host',schemas:[],invocations:remoteDescriptors(t=>({mode:'strict',typeSymbol:t==='string'?'string':'unknown',create:()=>t==='string'?z.string():z.unknown()})),model:{services:[{key:'stimulus',exportName:'StimulusService',description:'Stimulus Control host service',summary:'Generic goal-first image-stimulus workflow',jsDoc:'',tags:[],members:Object.keys(REMOTE_METHODS).map(m=>({kind:'method',name:m,signature:`${m}(...): Promise<unknown>`,types:[]})),types:[]}],events:[],objects:[]}};
