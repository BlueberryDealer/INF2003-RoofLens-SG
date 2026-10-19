import { useEffect } from 'react';
import L from 'leaflet';
import { MapContainer, Marker, TileLayer, Tooltip, useMap } from 'react-leaflet';
import { useNavigate } from 'react-router-dom';
import { flatLabel, money, rowKey, title } from './ui';

const SINGAPORE = [1.3521, 103.8198];

// The area OneMap draws tiles for. Outside it Leaflet shows an empty grey
// background, which is what appeared above the map on tall screens: zoom 11
// on a full-height map shows more of Johor than OneMap covers.
export const ONEMAP_BOUNDS = L.latLngBounds([1.144, 103.535], [1.494, 104.502]);

// Keeps the view inside OneMap's tiles: panning stops at the edge (maxBounds,
// set on the map), and the furthest zoom-out allowed is the one where the
// whole view still fits inside the tiles. That depends on the map's size, so it
// is worked out again whenever the map is resized.
export function KeepInsideSingapore() {
  const map = useMap();
  useEffect(() => {
    const fit = () => {
      // zoomSnap 0.25 allows in-between zoom levels, so a tall map can still
      // show the whole island instead of jumping a full level closer.
      map.setMinZoom(Math.max(11, map.getBoundsZoom(ONEMAP_BOUNDS, true)));
    };
    fit();
    map.on('resize', fit);
    return () => { map.off('resize', fit); };
  }, [map]);
  return null;
}

// Numbered pins, matching the numbers on the result cards.
const pin = (n, active) => L.divIcon({
  className: '',
  html: `<span class="map-pin${active ? ' active' : ''}">${n}</span>`,
  iconSize: [30, 30],
  iconAnchor: [15, 15],
});

// Zoom the map to show every result whenever the results change.
function FitResults({ points }) {
  const map = useMap();
  useEffect(() => {
    if (points.length === 1) map.setView(points[0], 15);
    else if (points.length > 1) map.fitBounds(points, { padding: [40, 40], maxZoom: 15 });
    else map.setView(SINGAPORE, 11);
  }, [map, JSON.stringify(points)]);  // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

export default function ResultsMap({ results, active, onHover }) {
  const navigate = useNavigate();
  // One pin per building. With "All flat types" a building can be in the list
  // more than once; its pin shows its best-ranked row and lists the others.
  const byBlock = new Map();
  results.filter((r) => r.lat != null && r.lng != null).forEach((r) => {
    if (!byBlock.has(r.block_id)) byBlock.set(r.block_id, []);
    byBlock.get(r.block_id).push(r);
  });
  const placed = [...byBlock.values()].map((rows) => ({ ...rows[0], rows }));
  return (
    <MapContainer center={SINGAPORE} zoom={11} minZoom={11} maxZoom={18} className="results-map" scrollWheelZoom
                  maxBounds={ONEMAP_BOUNDS} maxBoundsViscosity={1} zoomSnap={0.25} zoomDelta={0.5}>
      <KeepInsideSingapore />
      <TileLayer url="https://www.onemap.gov.sg/maps/tiles/Default/{z}/{x}/{y}.png" maxZoom={19}
                 attribution='Map: <a href="https://www.onemap.gov.sg/">OneMap</a> © Singapore Land Authority' />
      <FitResults points={placed.map((r) => [r.lat, r.lng])} />
      {placed.map((r) => (
        <Marker key={r.block_id} position={[r.lat, r.lng]} icon={pin(r.rank, r.rows.some((x) => rowKey(x) === active))}
                zIndexOffset={r.rows.some((x) => rowKey(x) === active) ? 1000 : 0}
                eventHandlers={{
                  click: () => navigate(`/blocks/${r.block_id}?flat_type=${encodeURIComponent(r.flat_type)}`),
                  mouseover: () => onHover(rowKey(r)),
                  mouseout: () => onHover(null),
                }}>
          <Tooltip direction="top" offset={[0, -14]}>
            Blk {r.address.split(' ')[0]} {title(r.address.split(' ').slice(1).join(' '))}
            {r.rows.map((x) => <div key={x.flat_type}>#{x.rank} {flatLabel(x.flat_type)}: {money(x.median_price)}</div>)}
          </Tooltip>
        </Marker>
      ))}
    </MapContainer>
  );
}
