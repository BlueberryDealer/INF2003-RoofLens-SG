// Tries to insert valid and invalid documents and checks MongoDB accepts or
// rejects each one as designed. Then checks the geo index answers "nearest MRT".
// All test documents use negative / "test:" ids and are deleted at the end.
//
//   docker cp database/mongodb/tests/01_schema_checks.js rooflens-mongodb:/tmp/
//   docker exec rooflens-mongodb sh -c 'mongosh -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" \
//       --authenticationDatabase admin "$MONGO_INITDB_DATABASE" --quiet --file /tmp/01_schema_checks.js'
//
// Note: mongosh stores a whole number like 1985 as a 32-bit int automatically,
// so to test the "must be an integer" rule we force a real double with Double().
// (From Python, 1985.0 is a float and is sent as a double.)

let pass = 0, fail = 0;
function expect(label, shouldSucceed, fn) {
  let ok = true, msg = '';
  try { fn(); } catch (e) { ok = false; msg = e.message.split('\n')[0]; }
  const good = ok === shouldSucceed;
  good ? pass++ : fail++;
  print(`${good ? 'PASS' : 'FAIL'}  ${shouldSucceed ? 'accept' : 'reject'}  ${label}` +
        (!good ? `   <- ${msg || 'was accepted'}` : ''));
}

const now = new Date();
const goodBlock = {
  _id: NumberInt(-1),
  address: { block_no: '406', street_name: 'TEST ST 1', town: 'TEST TOWN' },
  lease_commence_year: NumberInt(1985),
  location: { type: 'Point', coordinates: [103.8500, 1.3600] },   // [lng, lat]
  price_summary: [{ flat_type: '4 ROOM', txn_count: NumberInt(12), median_price: 560000, median_psm: 5384.6 }],
  sync: { source_version: NumberInt(1), synced_at: now },
};

print('--- block_profiles');
expect('valid block profile', true, () => db.block_profiles.insertOne(goodBlock));
const { sync: _omit, ...noSync } = goodBlock;
expect('missing sync metadata', false, () => db.block_profiles.insertOne({ ...noSync, _id: NumberInt(-2) }));
expect('swapped coordinates [lat, lng]', false, () => db.block_profiles.insertOne(
  { ...goodBlock, _id: NumberInt(-3), location: { type: 'Point', coordinates: [1.36, 103.85] } }));
expect('lease year 1900', false, () => db.block_profiles.insertOne(
  { ...goodBlock, _id: NumberInt(-4), lease_commence_year: NumberInt(1900) }));
expect('lease year stored as a double', false, () => db.block_profiles.insertOne(
  { ...goodBlock, _id: NumberInt(-5), lease_commence_year: Double(1985) }));
expect('4 recent reviews embedded (subset max 3)', false, () => db.block_profiles.insertOne(
  { ...goodBlock, _id: NumberInt(-6), reviews: { count: NumberInt(4), recent: [{}, {}, {}, {}] } }));

print('--- amenities (polymorphic)');
expect('valid MRT station', true, () => db.amenities.insertOne(
  { _id: 'test:mrt-near', type: 'mrt', name: 'Test Near MRT', station_name: 'TEST NEAR', rail_type: 'MRT', sync: {},
    location: { type: 'Point', coordinates: [103.8510, 1.3605] } }));
expect('valid MRT station (further away, ~560 m)', true, () => db.amenities.insertOne(
  { _id: 'test:mrt-far', type: 'mrt', name: 'Test Far MRT', station_name: 'TEST FAR', rail_type: 'MRT', sync: {},
    location: { type: 'Point', coordinates: [103.8540, 1.3630] } }));
expect('valid MRT station (outside 1 km, ~1.2 km)', true, () => db.amenities.insertOne(
  { _id: 'test:mrt-out', type: 'mrt', name: 'Test Out-of-range MRT', station_name: 'TEST OUT', rail_type: 'MRT', sync: {},
    location: { type: 'Point', coordinates: [103.8600, 1.3650] } }));
expect('valid school with CCAs', true, () => db.amenities.insertOne(
  { _id: 'test:school', type: 'school', name: 'Test Primary', level: 'primary', has_primary: true, sync: {},
    ccas: ['Robotics', 'Choir'], location: { type: 'Point', coordinates: [103.8490, 1.3590] } }));
expect('school without level', false, () => db.amenities.insertOne(
  { _id: 'test:school-bad', type: 'school', name: 'Bad School', sync: {},
    location: { type: 'Point', coordinates: [103.85, 1.36] } }));
expect('MRT without station_name / rail_type', false, () => db.amenities.insertOne(
  { _id: 'test:mrt-bad', type: 'mrt', name: 'Bad MRT', sync: {},
    location: { type: 'Point', coordinates: [103.85, 1.36] } }));
expect('valid park (centre point + boundary)', true, () => db.amenities.insertOne(
  { _id: 'test:park', type: 'park', name: 'Test Park', area_ha: 2.1, sync: {},
    location: { type: 'Point', coordinates: [103.853, 1.360] },
    boundary: { type: 'Polygon', coordinates: [[[103.852, 1.359], [103.854, 1.359], [103.854, 1.361], [103.852, 1.361], [103.852, 1.359]]] } }));
expect('park without boundary', false, () => db.amenities.insertOne(
  { _id: 'test:park-bad', type: 'park', name: 'Bad Park', area_ha: 2.1, sync: {},
    location: { type: 'Point', coordinates: [103.853, 1.360] } }));
expect('amenity without sync metadata', false, () => db.amenities.insertOne(
  { _id: 'test:nosync', type: 'hawker', name: 'No Sync', status: 'Existing', is_open: true,
    location: { type: 'Point', coordinates: [103.85, 1.36] } }));
expect('unknown amenity type', false, () => db.amenities.insertOne(
  { _id: 'test:casino', type: 'casino', name: 'Nope', sync: {},
    location: { type: 'Point', coordinates: [103.85, 1.36] } }));

print('--- reviews');
// A fresh object per insert: the driver adds _id to whatever object it inserts,
// so reusing one object would make later inserts fail on a duplicate _id
// instead of on the rule we are actually testing.
const review = (o = {}) => ({ block_id: NumberInt(-1), user_id: NumberInt(-1), rating: NumberInt(4),
                 aspects: { noise: NumberInt(3), cleanliness: NumberInt(5) },
                 tags: ['quiet', 'near mrt'], text: 'test review', created_at: now, status: 'visible', ...o });
expect('valid review', true, () => db.reviews.insertOne(review()));
expect('second review by same user for same block', false, () => db.reviews.insertOne(review()));
expect('rating 6', false, () => db.reviews.insertOne(review({ user_id: NumberInt(-2), rating: NumberInt(6) })));
expect('aspect rating 0', false, () => db.reviews.insertOne(
  review({ user_id: NumberInt(-3), aspects: { noise: NumberInt(0) } })));
expect('duplicate tags', false, () => db.reviews.insertOne(review({ user_id: NumberInt(-4), tags: ['quiet', 'quiet'] })));
expect('different user, same block', true, () => db.reviews.insertOne(review({ user_id: NumberInt(-5) })));

print('--- market_snapshots (bucket)');
const snap = (o = {}) => ({ town: 'TEST TOWN', flat_type: '4 ROOM', year: NumberInt(2024), sync: {},
               months: [{ month: NumberInt(1), txn_count: NumberInt(30), median_price: 550000 }], ...o });
expect('valid yearly bucket', true, () => db.market_snapshots.insertOne(snap()));
expect('second bucket for same town/type/year', false, () => db.market_snapshots.insertOne(snap()));
expect('month 13', false, () => db.market_snapshots.insertOne(
  snap({ year: NumberInt(2025), months: [{ month: NumberInt(13), txn_count: NumberInt(1), median_price: 1 }] })));

print('--- geo index: nearest MRT within 1 km of the test block');
const nearest = db.amenities.aggregate([
  { $geoNear: { near: goodBlock.location, distanceField: 'distance_m', spherical: true,
                maxDistance: 1000, query: { type: 'mrt', _id: /^test:/ } } },
  { $project: { _id: 1, distance_m: { $round: ['$distance_m', 0] } } },
]).toArray();
printjson(nearest);
expect('returns the 2 stations within 1 km, nearest first, excludes the 1.2 km one', true, () => {
  const ids = nearest.map(d => d._id).join(',');
  if (ids !== 'test:mrt-near,test:mrt-far') throw new Error('got ' + ids);
});

// ---------------------------------------------------------------- cleanup
db.block_profiles.deleteMany({ _id: { $lt: 0 } });
db.amenities.deleteMany({ _id: /^test:/ });
db.reviews.deleteMany({ block_id: { $lt: 0 } });
db.market_snapshots.deleteMany({ town: 'TEST TOWN' });

print(`\n${pass} passed, ${fail} failed`);
