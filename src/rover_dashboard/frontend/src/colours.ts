// The colours of the dashboard, the same as in theme.css (canvases cannot read CSS variables cheaply).
export const C = {
  back: '#040d11',
  band: '#091a1f',
  line: '#24585e',
  dim: '#2c7e7c',
  text: '#48d4c4',
  bright: '#d6fffa',
  accent: '#2fd6c2',
  warn: '#ffba50',
  bad: '#ff6262',
  off: '#5c7076',
  depth: '#ff9a1f', // an obstacle of the depth camera (the rover's only sensor of the ground)
  noGo: '#ff3b3b',
  object: '#ffe066',
  path: '#b98cff', // the map's path: where the rover has been
} as const;
