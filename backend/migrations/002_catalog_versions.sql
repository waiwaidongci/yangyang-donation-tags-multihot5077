CREATE TABLE catalog_versions (
    version integer PRIMARY KEY CHECK (version >= 1),
    slots jsonb NOT NULL CHECK (jsonb_typeof(slots) = 'array'),
    slot_count integer NOT NULL CHECK (slot_count BETWEEN 1 AND 64),
    frozen_slots jsonb NOT NULL CHECK (jsonb_typeof(frozen_slots) = 'array'),
    support integer NOT NULL CHECK (support BETWEEN 1 AND 15),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- A run may pin an already issued catalog so its bitmap is read by fixed
-- slots; NULL keeps the original behavior of fitting the catalog per batch.
ALTER TABLE runs ADD COLUMN catalog_version integer
    REFERENCES catalog_versions(version);

CREATE TABLE station_holds (
    station text NOT NULL,
    version integer NOT NULL REFERENCES catalog_versions(version),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (station, version)
);

CREATE TABLE deactivations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station text NOT NULL,
    version integer NOT NULL REFERENCES catalog_versions(version),
    tag text,
    recorded_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (station, version, tag),
    CHECK ((tag IS NULL) OR (char_length(tag) BETWEEN 1 AND 64))
);

CREATE UNIQUE INDEX deactivations_one_whole_batch
    ON deactivations (station, version) WHERE tag IS NULL;
CREATE INDEX deactivations_scope ON deactivations (station, version);
