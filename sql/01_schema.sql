-- Core schema. Safe to re-run: never drops data.
INSTALL spatial;
LOAD spatial;

CREATE TABLE IF NOT EXISTS locations_crosswalk (
    location_id          VARCHAR PRIMARY KEY,
    state                VARCHAR DEFAULT 'Karnataka',
    district             VARCHAR,
    taluk                VARCHAR,
    hobli                VARCHAR,
    village_canonical    VARCHAR,
    planning_authority   VARCHAR,          -- HPA / STRR_LPA / MUDA_MANDYA / ...
    jurisdiction_type    VARCHAR CHECK (jurisdiction_type IN ('URBAN', 'MUNICIPAL', 'GRAM_PANCHAYAT')),
    sro_name             VARCHAR,
    kaveri_village_name  VARCHAR,
    kaveri_code          VARCHAR,          -- does NOT match bhoomi_village_code
    bhoomi_village_code  VARCHAR,
    rera_aliases         VARCHAR[],
    lat                  DOUBLE,
    lon                  DOUBLE,
    crosswalk_status     VARCHAR
);

-- One row per rate cell, so a gazette row with five rates gives five rows.
-- Unpriced gazette rows (headings) are kept with a NULL rate, so serials reconcile.
CREATE TABLE IF NOT EXISTS guidance_values (
    gv_id                VARCHAR PRIMARY KEY,
    location_id          VARCHAR REFERENCES locations_crosswalk (location_id),
    sro_name             VARCHAR,
    raw_serial_no        VARCHAR,          -- as printed, including misprints
    ward_or_hobli        VARCHAR,
    block_no             VARCHAR,
    raw_village_name     VARCHAR,          -- English cell
    raw_kannada_name     VARCHAR,          -- legacy font encoding, verbatim
    survey_or_road_band  VARCHAR,          -- 'BASE' for a village's general rate
    attached_survey_nos  VARCHAR,          -- survey numbers (Hoskote) or PIDs (Mandya)
    land_category        VARCHAR CHECK (land_category IN (
        'AGRI_DRY', 'AGRI_WET', 'AGRI_GARDEN',
        'SITE_GRAMATANA', 'SITE_APPROVED', 'SITE_INDUSTRIAL', 'SITE_MUNICIPAL',
        'APARTMENT_SBUA', 'VILLA_PLOT',    -- audit only, see v_guidance_land
        'AGRICULTURAL', 'DC_CONVERTED', 'GP_ESWATHU', 'RERA_PLOTTED')),
    raw_rate_value       DOUBLE,
    raw_rate_unit        VARCHAR,
    rate_per_sqft        DOUBLE,
    rate_per_acre        DOUBLE,
    is_catchall_band     BOOLEAN,
    effective_date       DATE,
    source_pdf           VARCHAR,
    page_no              INTEGER,          -- PDF page, not printed page
    parse_confidence     DOUBLE,           -- 1.0 read directly, 0.5 part inferred
    needs_manual_review  BOOLEAN,
    review_reason        VARCHAR,          -- reasons separated by ';'
    raw_source_row       VARCHAR           -- JSON of every cell as extracted
);

-- The *_raw, pincode and source_file columns are additions to the Milestone 1
-- column list, so that district/taluk normalization never destroys source values.
CREATE TABLE IF NOT EXISTS rera_projects (
    rera_id                   VARCHAR PRIMARY KEY,
    project_name              VARCHAR,
    promoter_name             VARCHAR,
    district                  VARCHAR,     -- normalized
    taluk                     VARCHAR,     -- normalized
    village_or_address        VARCHAR,     -- NULL: the source has no address field
    project_type              VARCHAR,     -- raw source value
    is_plotted                BOOLEAN,
    status                    VARCHAR,
    approval_date             DATE,
    original_completion_date  DATE,
    revised_completion_date   DATE,        -- latest date on file; equals original if never extended
    delay_months              DOUBLE,      -- (revised - original) days / 30.4375
    total_units               INTEGER,
    raw_source_date           DATE,        -- source "as_of"
    ingested_at               TIMESTAMP,
    district_raw              VARCHAR,
    taluk_raw                 VARCHAR,
    pincode                   VARCHAR,
    source_file               VARCHAR
);

CREATE TABLE IF NOT EXISTS registered_transactions (
    txn_id              VARCHAR PRIMARY KEY,
    location_id         VARCHAR REFERENCES locations_crosswalk (location_id),
    survey_no           VARCHAR,
    land_category       VARCHAR CHECK (land_category IN ('AGRICULTURAL', 'DC_CONVERTED', 'GP_ESWATHU', 'RERA_PLOTTED')),
    doc_no              VARCHAR,
    sro_name            VARCHAR,
    reg_date            DATE,
    doc_type            VARCHAR,
    raw_area            DOUBLE,
    raw_area_unit       VARCHAR,
    area_sqft           DOUBLE,
    area_acres          DOUBLE,
    declared_value_inr  DOUBLE,
    price_per_sqft      DOUBLE,
    price_per_acre      DOUBLE,
    source_doc          VARCHAR,
    parse_confidence    DOUBLE
);

CREATE TABLE IF NOT EXISTS asking_prices (
    listing_id         VARCHAR PRIMARY KEY,
    location_id        VARCHAR REFERENCES locations_crosswalk (location_id),
    land_category      VARCHAR CHECK (land_category IN ('AGRICULTURAL', 'DC_CONVERTED', 'GP_ESWATHU', 'RERA_PLOTTED')),
    listing_title      VARCHAR,
    survey_or_project  VARCHAR,
    area_sqft          DOUBLE,
    area_acres         DOUBLE,
    asking_price_inr   DOUBLE,
    price_per_sqft     DOUBLE,
    price_per_acre     DOUBLE,
    source             VARCHAR,
    source_url         VARCHAR,
    captured_date      DATE,
    is_outlier         BOOLEAN,
    notes              VARCHAR
);

CREATE TABLE IF NOT EXISTS ground_truth_notes (
    note_id                VARCHAR PRIMARY KEY,
    location_id            VARCHAR REFERENCES locations_crosswalk (location_id),
    survey_or_project      VARCHAR,
    land_category          VARCHAR CHECK (land_category IN ('AGRICULTURAL', 'DC_CONVERTED', 'GP_ESWATHU', 'RERA_PLOTTED')),
    quoted_price_per_sqft  DOUBLE,
    quoted_price_per_acre  DOUBLE,
    broker_or_contact      VARCHAR,
    approval_claimed       VARCHAR,
    legal_flags            VARCHAR,
    visit_date             DATE,
    notes                  VARCHAR
);

CREATE TABLE IF NOT EXISTS infra_catalysts (
    catalyst_id    VARCHAR PRIMARY KEY,
    district       VARCHAR,
    taluk          VARCHAR,
    name           VARCHAR,
    category       VARCHAR,
    status         VARCHAR CHECK (status IN ('ANNOUNCED', 'APPROVED', 'FUNDED_ACQUIRED', 'UNDER_CONSTRUCTION', 'COMPLETED', 'STALLED')),
    source_url     VARCHAR,
    verified_date  DATE,
    notes          VARCHAR
);

-- Milestone 3 additions: raw values as typed in the CSV files, and which file a row came from.
-- 06_load_ground_truth.py only replaces rows that have a source_file.
ALTER TABLE registered_transactions ADD COLUMN IF NOT EXISTS is_outlier BOOLEAN;
ALTER TABLE registered_transactions ADD COLUMN IF NOT EXISTS notes VARCHAR;
ALTER TABLE registered_transactions ADD COLUMN IF NOT EXISTS raw_location VARCHAR;
ALTER TABLE registered_transactions ADD COLUMN IF NOT EXISTS location_note VARCHAR;
ALTER TABLE registered_transactions ADD COLUMN IF NOT EXISTS source_file VARCHAR;

ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS raw_area DOUBLE;
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS raw_area_unit VARCHAR;
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS road_width_ft DOUBLE;
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS approval_claimed VARCHAR;
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS raw_location VARCHAR;
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS location_note VARCHAR;
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS source_file VARCHAR;
-- When the seller posted the listing; NULL if unknown. Age is COALESCE(listing_date, captured_date).
ALTER TABLE asking_prices ADD COLUMN IF NOT EXISTS listing_date DATE;

ALTER TABLE ground_truth_notes ADD COLUMN IF NOT EXISTS raw_quoted_rate DOUBLE;
ALTER TABLE ground_truth_notes ADD COLUMN IF NOT EXISTS raw_quoted_unit VARCHAR;
ALTER TABLE ground_truth_notes ADD COLUMN IF NOT EXISTS is_outlier BOOLEAN;
ALTER TABLE ground_truth_notes ADD COLUMN IF NOT EXISTS raw_location VARCHAR;
ALTER TABLE ground_truth_notes ADD COLUMN IF NOT EXISTS location_note VARCHAR;
ALTER TABLE ground_truth_notes ADD COLUMN IF NOT EXISTS source_file VARCHAR;

ALTER TABLE infra_catalysts ADD COLUMN IF NOT EXISTS hobli_list VARCHAR;
ALTER TABLE infra_catalysts ADD COLUMN IF NOT EXISTS expected_year INTEGER;
ALTER TABLE infra_catalysts ADD COLUMN IF NOT EXISTS source_file VARCHAR;

-- Milestone 4: one row per parcel checked. TRUE = verified, FALSE = checked and failed,
-- NULL = not checked. The score columns are computed by 06_load_ground_truth.py.
CREATE TABLE IF NOT EXISTS parcel_legal_checks (
    check_id                     VARCHAR PRIMARY KEY,
    location_id                  VARCHAR REFERENCES locations_crosswalk (location_id),
    survey_or_project            VARCHAR,
    land_category                VARCHAR CHECK (land_category IN ('AGRICULTURAL', 'DC_CONVERTED', 'GP_ESWATHU', 'RERA_PLOTTED')),
    checked_date                 DATE,
    rtc_pahani_verified          BOOLEAN,
    mr_mutation_verified         BOOLEAN,
    ptcl_scst_clear              BOOLEAN,
    sketch_11e_phodi_verified    BOOLEAN,
    ec_post2004_clear            BOOLEAN,
    sec95_conversion_verified    BOOLEAN,
    alienation_sketch_verified   BOOLEAN,
    masterplan_zone_clear        BOOLEAN,
    eswathu_form9_11b_verified   BOOLEAN,
    authority_sanction_verified  BOOLEAN,
    rera_verified                BOOLEAN,
    mca_spv_checked              BOOLEAN,
    legal_readiness_score        DOUBLE CHECK (legal_readiness_score BETWEEN 0 AND 100),
    meets_category_threshold     BOOLEAN,
    missing_checks               VARCHAR,
    source_docs                  VARCHAR,
    notes                        VARCHAR,
    raw_location                 VARCHAR,
    location_note                VARCHAR,
    source_file                  VARCHAR
);

-- Milestone 4B: which revision a guidance row belongs to, and how far to trust its source.
-- source_tier: OFFICIAL_GAZETTE or SECONDARY_COPY. Read current rates through v_guidance_current.
ALTER TABLE guidance_values ADD COLUMN IF NOT EXISTS source_tier VARCHAR;
ALTER TABLE guidance_values ADD COLUMN IF NOT EXISTS fiscal_year VARCHAR;
UPDATE guidance_values SET source_tier = 'OFFICIAL_GAZETTE', fiscal_year = '2023-24'
WHERE fiscal_year IS NULL AND effective_date = DATE '2023-10-01';
