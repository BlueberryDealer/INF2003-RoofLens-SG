// Illustrations drawn in code (SVG): no stock photos, so nothing pretends to be
// a photo of a specific building. Heights come from real data where we have it.

// HDB-facade pastels: [wall, darker trim, window]
const PASTELS = [
  ['#BDE5D3', '#8FCBB2', '#E9F6F0'], // mint
  ['#FFD8C2', '#F2B596', '#FFF1E8'], // peach
  ['#CFE3FF', '#A3C5F5', '#EEF5FF'], // sky
  ['#E3D7FF', '#C3AEF2', '#F4EFFF'], // lilac
];

// The same block always gets the same colour.
const pick = (key) => {
  let h = 0;
  for (const c of String(key)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return PASTELS[h % PASTELS.length];
};

/**
 * One HDB slab block, its number painted near the top of the facade.
 * Height follows the highest storey sold in the building (4 to 50 storeys).
 */
export function BlockArt({ number, storeys = 12, seed, className = '', label = true }) {
  const [wall, trim, glass] = pick(seed ?? number);
  const floors = Math.max(4, Math.min(50, storeys || 12));
  const h = Math.min(96, 40 + (floors / 40) * 56);   // 4 storeys ~46px ... 40+ storeys 96px of the 120-high scene
  const top = 108 - h;
  const rows = Math.min(12, Math.max(3, Math.round(floors / 3)));
  const rowH = (h - 18) / rows;
  return (
    <svg viewBox="0 0 160 120" className={`block-art ${className}`} role="img"
         aria-label={label ? `Illustration of block ${number}, about ${floors} storeys` : undefined}
         aria-hidden={label ? undefined : true}>
      <rect width="160" height="120" fill="#F2F6FC" />
      <circle cx="132" cy="24" r="10" fill="#FFE7A3" />
      {/* a paler neighbour behind, for depth */}
      <rect x="96" y={Math.max(30, top + 18)} width="44" height={108 - Math.max(30, top + 18)} rx="2" fill={trim} opacity="0.35" />
      {/* the block */}
      <rect x="30" y={top} width="76" height={h} rx="3" fill={wall} />
      <rect x="30" y={top} width="76" height="5" rx="2" fill={trim} />
      {Array.from({ length: rows }).map((_, r) => (
        <g key={r}>
          {[38, 52, 66, 80, 94].map((x) => (
            <rect key={x} x={x - 3} y={top + 14 + r * rowH} width="8" height={Math.max(2.5, rowH * 0.45)} rx="1" fill={glass} />
          ))}
        </g>
      ))}
      {/* void deck */}
      <rect x="30" y="100" width="76" height="8" fill={trim} />
      {[40, 58, 76, 94].map((x) => <rect key={x} x={x} y="100" width="3" height="8" fill={wall} />)}
      {/* painted block number */}
      <text x="68" y={top + 13} textAnchor="middle" className="block-art-no">{number}</text>
      {/* ground and a tree */}
      <rect x="0" y="108" width="160" height="12" fill="#DCEFE3" />
      <circle cx="18" cy="98" r="9" fill="#9ED4B4" />
      <rect x="17" y="100" width="2.5" height="9" fill="#7BAF92" />
    </svg>
  );
}

// A row of pastel blocks for page headers and empty states.
export function Skyline({ className = '' }) {
  const base = [[46, 70], [40, 52], [54, 84], [38, 46], [50, 66], [44, 92], [56, 58], [40, 76],
                [52, 48], [46, 88], [42, 60], [58, 72], [40, 50], [50, 82], [44, 62]];
  const blocks = [];
  for (let x = 0, i = 0; x < 1900; i += 1) {         // repeat the pattern across a wide scene
    const [w, h] = base[i % base.length];
    blocks.push([x, w, h]);
    x += w + 6 + (i % 3) * 3;
  }
  return (
    <svg viewBox="0 0 1900 110" preserveAspectRatio="xMidYMax slice" className={`skyline ${className}`} aria-hidden="true">
      {blocks.map(([x, w, h], i) => {
        const [wall, , glass] = PASTELS[i % PASTELS.length];
        return (
          <g key={x}>
            <rect x={x} y={110 - h} width={w} height={h} rx="3" fill={wall} />
            {Array.from({ length: Math.floor((h - 14) / 12) }).map((_, r) => (
              <rect key={r} x={x + 7} y={110 - h + 10 + r * 12} width={w - 14} height="4" rx="1" fill={glass} opacity="0.9" />
            ))}
          </g>
        );
      })}
    </svg>
  );
}

// Simple line icons for amenities.
const PATHS = {
  mrt: <><rect x="5" y="3" width="14" height="14" rx="3" /><path d="M5 11h14M9 21l-2-4M15 21l2-4" /><circle cx="9" cy="14" r="0.8" /><circle cx="15" cy="14" r="0.8" /></>,
  school: <><path d="M3 9l9-5 9 5-9 5z" /><path d="M7 11v5c3 2 7 2 10 0v-5" /></>,
  hawker: <><path d="M4 12h16a8 8 0 0 1-16 0z" /><path d="M9 4c0 2 2 2 2 4M14 4c0 2 2 2 2 4" /></>,
  park: <><circle cx="12" cy="9" r="6" /><path d="M12 15v6M9 21h6" /></>,
  lease: <><circle cx="12" cy="12" r="8" /><path d="M12 7v5l3 2" /></>,
  clinic: <><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M12 8v8M8 12h8" /></>,
  preschool: <><path d="M4 20V10l8-6 8 6v10z" /><circle cx="12" cy="13" r="2" /><path d="M9 20v-2a3 3 0 0 1 6 0v2" /></>,
  supermarket: <><path d="M3 4h2l2.4 10.5a1 1 0 0 0 1 .8h8.9a1 1 0 0 0 1-.8L20 8H6.2" /><circle cx="9" cy="19" r="1.3" /><circle cx="17" cy="19" r="1.3" /></>,
};

export function Icon({ name, size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="icon">
      {PATHS[name]}
    </svg>
  );
}
