// RoofLens SG — MongoDB collections, validators and indexes.
// Design rationale: docs/database-design/mongodb-design.md
//
// Runs automatically the first time a FRESH mongo volume starts
// (mounted into /docker-entrypoint-initdb.d). On an existing volume, run it by hand:
//   docker exec rooflens-mongodb sh -c 'mongosh -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" \
//       --authenticationDatabase admin --quiet --file /docker-entrypoint-initdb.d/01_collections.js'
// (the password comes from the container's environment, never the command line)
//
// Idempotent: creates missing collections, updates validators on existing ones,
// and createIndex() is a no-op when the index already exists.

db = db.getSiblingDB(process.env.MONGO_INITDB_DATABASE || db.getName());

function ensureCollection(name, options) {
  if (!db.getCollectionNames().includes(name)) {
    db.createCollection(name, options);
    print(`created   ${name}`);
  } else if (options.validator) {
    db.runCommand({ collMod: name, validator: options.validator,
                    validationLevel: 'strict', validationAction: 'error' });
    print(`validated ${name} (validator updated)`);
  } else {
    print(`exists    ${name}`);
  }
}

const INT = ['int', 'long'];

// A collection can have only ONE text index. If an older run of this script made
// one on other fields, createIndex() fails with "equivalent index already exists",
// so a text index with different fields is dropped first.
function ensureTextIndex(name, fields) {
  const wanted = Object.keys(fields).sort().join(',');
  for (const ix of db[name].getIndexes()) {
    if (ix.key._fts === 'text' && Object.keys(ix.weights).sort().join(',') !== wanted) {
      db[name].dropIndex(ix.name);
      print(`dropped   ${name}.${ix.name} (text index fields changed)`);
    }
  }
  db[name].createIndex(fields);
}

// GeoJSON stores [longitude, latitude] — the reverse of how people usually say it.
// Bounding the two positions to Singapore makes the classic swapped-coordinates
// bug fail at insert time instead of silently placing a block in the Indian Ocean.
const sgPoint = {
  bsonType: 'object',
  required: ['type', 'coordinates'],
  properties: {
    type: { enum: ['Point'] },
    coordinates: {
      bsonType: 'array', minItems: 2, maxItems: 2,
      items: [
        { bsonType: 'number', minimum: 103.55, maximum: 104.10, description: 'longitude' },
        { bsonType: 'number', minimum: 1.15,   maximum: 1.48,   description: 'latitude' },
      ],
    },
  },
};

// ------------------------------------------------------------------ block_profiles
// One document per building: everything the block detail page needs, in ONE read.
// A projection of Postgres (silver/gold) + review summary. Rebuildable.
ensureCollection('block_profiles', {
  validator: { $jsonSchema: {
    bsonType: 'object',
    required: ['_id', 'address', 'lease_commence_year', 'sync'],
    properties: {
      _id: { bsonType: INT, description: 'same value as silver.block.block_id' },
      address: {
        bsonType: 'object', required: ['block_no', 'street_name', 'town'],
        properties: {
          block_no:    { bsonType: 'string' },
          street_name: { bsonType: 'string' },
          town:        { bsonType: 'string' },
        },
      },
      lease_commence_year: { bsonType: INT, minimum: 1960, maximum: 2100 },
      location: sgPoint,
      price_summary: {               // one entry per flat type sold in this block
        bsonType: 'array',
        items: {
          bsonType: 'object', required: ['flat_type', 'txn_count'],
          properties: {
            flat_type:    { bsonType: 'string' },
            txn_count:    { bsonType: INT, minimum: 0 },
            median_price: { bsonType: 'number', minimum: 0 },
            median_psm:   { bsonType: 'number', minimum: 0 },
          },
        },
      },
      amenities: { bsonType: 'object' },
      reviews: {                     // owned by the review write path, NOT the sync job
        bsonType: 'object',
        properties: {
          count:      { bsonType: INT, minimum: 0 },
          rating_sum: { bsonType: INT, minimum: 0 },
          recent:     { bsonType: 'array', maxItems: 3 },   // subset pattern
        },
      },
      sync: {
        bsonType: 'object', required: ['source_version', 'synced_at'],
        properties: {
          source_version: { bsonType: ['int', 'long', 'string'] },
          synced_at:      { bsonType: 'date' },
        },
      },
    },
  } },
});
db.block_profiles.createIndex({ location: '2dsphere' });
db.block_profiles.createIndex({ 'address.town': 1 });
db.block_profiles.createIndex({ 'price_summary.flat_type': 1, 'price_summary.median_price': 1 });

// ------------------------------------------------------------------ amenities
// Polymorphic pattern: MRT/LRT exits, schools, hawker centres and parks share one
// collection and one geo index, but each type carries its own fields.
// (Relational equivalent: the ISA hierarchy silver.amenity -> mrt_exit | school | hawker_centre | park
//  | clinic | preschool | supermarket, the last three added by Postgres migration 030.)
//
// Revised after profiling the real data (analysis/05):
//   * LTA's file has no line information and its records are EXITS, so an mrt
//     document requires station_name + rail_type, not 'lines'.
//   * MOE uses 8 level labels; they map onto the enum below.
//   * Parks are polygons: 'location' is the park's centre (indexed, for $geoNear)
//     and 'boundary' holds the outline. Note: $geoNear on 'location' measures to the
//     CENTRE, while Postgres measures to the EDGE; comparisons must use one definition.
ensureCollection('amenities', {
  validator: { $jsonSchema: {
    bsonType: 'object',
    required: ['_id', 'type', 'name', 'location', 'sync'],
    properties: {
      _id:      { bsonType: 'string', description: 'silver.amenity.source_key, e.g. "mrt_exit:21404"' },
      type:     { enum: ['mrt', 'school', 'hawker', 'park', 'clinic', 'preschool', 'supermarket'] },
      name:     { bsonType: 'string' },
      location: sgPoint,
      boundary: { bsonType: 'object', required: ['type', 'coordinates'],
                  properties: { type: { enum: ['Polygon', 'MultiPolygon'] } } },          // park
      station_name: { bsonType: 'string' },                                              // mrt
      exit_code:    { bsonType: 'string' },                                              // mrt
      rail_type:    { enum: ['MRT', 'LRT'] },                                            // mrt
      level:      { enum: ['primary', 'secondary', 'junior_college', 'mixed', 'centralised_institute'] },
      has_primary: { bsonType: 'bool' },                                                 // school
      postal_code: { bsonType: 'string', pattern: '^[0-9]{6}$' },                        // school
      programmes: { bsonType: 'array', items: { bsonType: 'string' } },                  // clinic (CHAS, CDMP ...)
      status:     { bsonType: 'string' },                                                // hawker
      is_open:    { bsonType: 'bool' },                                                  // hawker
      stalls:     { bsonType: INT, minimum: 0 },                                         // hawker
      area_ha:    { bsonType: 'number', minimum: 0 },                                    // park
      hci_code:   { bsonType: 'string' },                                                // clinic
      centre_code: { bsonType: 'string' },                                               // preschool
      licence_no: { bsonType: 'string' },                                                // supermarket
      is_nature_reserve: { bsonType: 'bool' },                                           // park
      sync:       { bsonType: 'object' },
    },
    // Type-specific required fields.
    anyOf: [
      { properties: { type: { enum: ['mrt'] } },    required: ['station_name', 'rail_type'] },
      { properties: { type: { enum: ['school'] } }, required: ['level', 'has_primary'] },
      { properties: { type: { enum: ['hawker'] } }, required: ['status', 'is_open'] },
      { properties: { type: { enum: ['park'] } },   required: ['boundary', 'area_ha'] },
      { properties: { type: { enum: ['clinic'] } }, required: ['programmes'] },             // Postgres migration 030
      { properties: { type: { enum: ['preschool'] } } },
      { properties: { type: { enum: ['supermarket'] } }, required: ['licence_no'] },
    ],
  } },
});
db.amenities.createIndex({ type: 1, location: '2dsphere' });
ensureTextIndex('amenities', { name: 'text', station_name: 'text' });

// ------------------------------------------------------------------ reviews
// Owned by MongoDB (user-generated, variable structure). Referenced, not embedded,
// because a popular block could accumulate unbounded reviews.
ensureCollection('reviews', {
  validator: { $jsonSchema: {
    bsonType: 'object',
    required: ['block_id', 'user_id', 'rating', 'created_at', 'status'],
    properties: {
      block_id:   { bsonType: INT, description: 'silver.block.block_id' },
      user_id:    { bsonType: INT, description: 'Postgres users.user_id' },
      rating:     { bsonType: INT, minimum: 1, maximum: 5 },
      aspects: {                     // optional per-aspect ratings; any aspect name allowed
        bsonType: 'object',
        additionalProperties: { bsonType: INT, minimum: 1, maximum: 5 },
      },
      tags:       { bsonType: 'array', maxItems: 10, uniqueItems: true, items: { bsonType: 'string' } },
      text:       { bsonType: 'string', maxLength: 2000 },
      created_at: { bsonType: 'date' },
      helpful_votes: { bsonType: INT, minimum: 0 },
      helpful_by: { bsonType: 'array', uniqueItems: true, items: { bsonType: INT } },   // who voted (once each)
      status:     { enum: ['visible', 'hidden'] },
    },
  } },
});
db.reviews.createIndex({ user_id: 1, block_id: 1 }, { unique: true });  // one review per user per block
db.reviews.createIndex({ block_id: 1, created_at: -1 });               // "latest reviews for this block"
ensureTextIndex('reviews', { text: 'text', tags: 'text' });

// ------------------------------------------------------------------ market_snapshots
// Bucket pattern: one document per (town, flat type, YEAR) holding up to 12
// monthly figures. A 10-year trend chart reads 10 documents instead of 120.
ensureCollection('market_snapshots', {
  validator: { $jsonSchema: {
    bsonType: 'object',
    required: ['town', 'flat_type', 'year', 'months', 'sync'],
    properties: {
      town:      { bsonType: 'string' },
      flat_type: { bsonType: 'string' },
      year:      { bsonType: INT, minimum: 1990, maximum: 2100 },
      months: {
        bsonType: 'array', maxItems: 12,
        items: {
          bsonType: 'object', required: ['month', 'txn_count', 'median_price'],
          properties: {
            month:        { bsonType: INT, minimum: 1, maximum: 12 },
            txn_count:    { bsonType: INT, minimum: 0 },
            median_price: { bsonType: 'number', minimum: 0 },
            median_psm:   { bsonType: 'number', minimum: 0 },
          },
        },
      },
      sync: { bsonType: 'object' },
    },
  } },
});
db.market_snapshots.createIndex({ town: 1, flat_type: 1, year: 1 }, { unique: true });

// ------------------------------------------------------------------ search_events
// Time-series collection: MongoDB stores measurements in compressed internal
// buckets, and the TTL deletes events older than 90 days automatically.
if (!db.getCollectionNames().includes('search_events')) {
  db.createCollection('search_events', {
    timeseries: { timeField: 'ts', metaField: 'meta', granularity: 'minutes' },
    expireAfterSeconds: 60 * 60 * 24 * 90,
  });
  print('created   search_events (time-series, 90-day TTL)');
} else {
  print('exists    search_events');
}

print('MongoDB setup complete.');
