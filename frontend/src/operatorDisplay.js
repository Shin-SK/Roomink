export const densities = [
  { key: 'normal', label: '標準', scale: 1 },
  { key: 'compact', label: 'コンパクト', scale: 0.9 },
  { key: 'small', label: '最小', scale: 0.8 },
]

export function densityFor(key) {
  return densities.find(item => item.key === key) || densities[0]
}

// Pointer positions use viewport pixels. The timeline uses unscaled CSS pixels.
export function localGridPoint(event, grid) {
  const rect = grid.getBoundingClientRect()
  return {
    x: (event.clientX - rect.left) * (rect.width ? grid.offsetWidth / rect.width : 1),
    y: (event.clientY - rect.top) * (rect.height ? grid.offsetHeight / rect.height : 1),
  }
}
