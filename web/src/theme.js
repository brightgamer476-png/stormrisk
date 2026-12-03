// One palette for the whole app: water = indigo, trees = moss. Probability = how dark / how thick.
export const C = {
  ink: '#17212B',
  muted: '#667585',
  line: '#E3E8EE',
  bg: '#F3F5F8',
  panel: '#FFFFFF',
  road: '#C3CBC7',
  roadLine: '#FFFFFF',
  water: '#2F54C6',
  waterLight: '#BFD0F5',
  waterDeep: '#182D7A',
  tree: '#3F7D2E',
  treeLight: '#CFE5B8',
  treeDeep: '#21471A',
  amber: '#C98A0B',
}

export const waterRamp = (expr) => [
  'interpolate', ['linear'], expr,
  0, '#E4EBF9', 0.1, '#BFD0F5', 0.35, '#6E8EE0', 0.6, '#2F54C6', 0.9, '#182D7A',
]

export const treeRamp = (expr) => [
  'interpolate', ['linear'], expr,
  0, '#E6F0DC', 0.1, '#CFE5B8', 0.35, '#86B56A', 0.6, '#3F7D2E', 0.9, '#21471A',
]

// width grows with probability and with zoom
export const riskWidth = (expr) => [
  'interpolate', ['linear'], ['zoom'],
  11, ['+', 0.7, ['*', 3, expr]],
  16, ['+', 1.6, ['*', 9, expr]],
]

export const spotRadius = ['interpolate', ['linear'], ['zoom'], 10, 4, 14, 7, 17, 11]
// a ring drawn `extra` px outside the spot dot (MapLibre only allows ['zoom'] at the top of an expression)
export const ringRadius = (extra) => ['interpolate', ['linear'], ['zoom'], 10, 4 + extra, 14, 7 + extra, 17, 11 + extra]

export const pct = (p, digits = 0) => (p === null || p === undefined || Number.isNaN(p) ? '–' : `${(p * 100).toFixed(digits)}%`)
export const num = (v, digits = 0) =>
  v === null || v === undefined || Number.isNaN(v) ? '–' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: digits, minimumFractionDigits: digits })
export const lakh = (inr) => (inr === null || inr === undefined ? '–' : `₹${num(inr / 1e5, inr >= 1e7 ? 0 : 1)} lakh`)
