import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'

const page = readFileSync(new URL('./index.html', import.meta.url), 'utf8')
const script = page.split('<script>')[1].split('</script>')[0]
new vm.Script(script)
const dsp = {}
vm.runInNewContext(script.slice(script.indexOf('function sweep'),script.indexOf('function showReadings')), dsp)
const rate = 24000
const wave = dsp.sweep(rate)
const samples = new Float32Array(32768)
assert.equal(dsp.arrival(samples,wave,rate),null)
for (let i=0;i<samples.length;i++)samples[i]=Math.sin(i*.137)*.001
assert.equal(dsp.arrival(samples,wave,rate),null)
for (let i=0;i<wave.length;i++)samples[12841+i]-=wave[i]*.15
assert.ok(Math.abs(dsp.arrival(samples,wave,rate)-12841/rate)<.001)
assert.deepEqual(dsp.targets([123,208,105]),[85,0,103])
console.log('Calibration checks passed')
