-- The latest official gazette. Every current-rate view and script reads this, not the table, so
-- historical rows cannot be counted twice. Change the year here when a new gazette is loaded.
CREATE OR REPLACE VIEW v_guidance_current AS
SELECT * FROM guidance_values
WHERE fiscal_year = '2023-24' AND source_tier = 'OFFICIAL_GAZETTE';

-- Karnataka closing-cost helpers. Rates effective 2025-08-31,
-- Notification No. RD/46/MNMU/2025, as recorded in CLAUDE.md.
-- Cess and surcharge are charged on the stamp duty, not on the property value.
CREATE OR REPLACE VIEW v_closing_cost_rates AS
SELECT
    jurisdiction_type,
    0.05                                              AS stamp_duty_rate,
    0.05 * 0.10                                       AS cess_rate,
    0.05 * surcharge_on_duty                          AS surcharge_rate,
    0.02                                              AS registration_rate,
    0.05 * (1 + 0.10 + surcharge_on_duty) + 0.02      AS total_rate,
    DATE '2025-08-31'                                 AS effective_date
FROM (VALUES ('URBAN', 0.02), ('MUNICIPAL', 0.02), ('GRAM_PANCHAYAT', 0.03)) t (jurisdiction_type, surcharge_on_duty);

-- Ad hoc: SELECT * FROM closing_cost(5000000, 6000000, 'URBAN');
-- Base value is the higher of declared and guidance; a NULL guidance is reported, not hidden.
CREATE OR REPLACE MACRO closing_cost(declared_inr, guidance_inr, jurisdiction) AS TABLE
SELECT
    r.jurisdiction_type,
    b.base_value_inr,
    guidance_inr IS NULL                    AS guidance_missing,
    b.base_value_inr * r.stamp_duty_rate    AS stamp_duty_inr,
    b.base_value_inr * r.cess_rate          AS cess_inr,
    b.base_value_inr * r.surcharge_rate     AS surcharge_inr,
    b.base_value_inr * r.registration_rate  AS registration_fee_inr,
    b.base_value_inr * r.total_rate         AS total_closing_cost_inr
FROM v_closing_cost_rates r,
     (SELECT GREATEST(declared_inr, guidance_inr)::DOUBLE AS base_value_inr) b
WHERE r.jurisdiction_type = jurisdiction;

-- Annexure-1 area bands for the Mandya gazette (all Karnataka except Bengaluru Urban,
-- Bengaluru Rural, Ramanagara and coastal areas named there). Printed pp. 3-4, notes 1-2.
-- A band covers min_guntas < area <= max_guntas. site_rate_pct applies to the site rate,
-- subject to the farmland rate per sqm if higher; uplifts apply to the farmland rate.
-- The first band covers farmland or converted undeveloped land; the rest only converted land.
CREATE OR REPLACE VIEW v_annexure1_bands AS
SELECT
    'MANDYA_NON_BLR'                             AS rule_set,
    *,
    'VERIFIED_FROM_PDF_RECHECK_P3_VISUAL'        AS statutory_rule_status
FROM (VALUES
    (TRUE,  '<=5g',      0.0,  5.0,  1.00, NULL, NULL, NULL),
    (TRUE,  '>5-7.5g',   5.0,  7.5,  0.70, NULL, NULL, NULL),
    (TRUE,  '>7.5-10g',  7.5,  10.0, 0.65, NULL, NULL, NULL),
    (TRUE,  '>10-20g',   10.0, 20.0, 0.60, NULL, NULL, NULL),
    (TRUE,  '>20-40g',   20.0, 40.0, 0.55, NULL, NULL, NULL),
    (TRUE,  '>1 acre',   40.0, NULL, NULL, 0.55, 0.65, 0.80),
    (FALSE, '<=5g',      0.0,  5.0,  1.00, NULL, NULL, NULL),
    (FALSE, '>5-10g',    5.0,  10.0, NULL, 0.65, 0.65, 0.65),
    (FALSE, '>10g',      10.0, NULL, NULL, 0.55, 0.65, 0.80)
) t (inside_municipal, band, min_guntas, max_guntas, site_rate_pct,
     uplift_industrial, uplift_residential, uplift_commercial);

-- Mandya rate per sqm for one parcel, before road, corner and commercial uplifts.
-- purpose: AGRICULTURAL, INDUSTRIAL, RESIDENTIAL or COMMERCIAL.
-- road_class: NH, BYPASS, RING_ROAD, SH, MDR, ARTERIAL_80FT or NULL.
-- The uplifts are returned separately: the gazette does not say how they combine, and
-- they apply only where the tables give no specific rate. A missing input gives NULL.
-- SELECT * FROM annexure1_mandya(6, TRUE, 20000, 5000000, 'RESIDENTIAL', 'NH', FALSE, FALSE);
CREATE OR REPLACE MACRO annexure1_mandya(
    area_guntas, inside_limits, site_rate_sqm, agri_rate_acre, purpose, road_class,
    is_corner, is_unlisted_commercial_site
) AS TABLE
SELECT
    b.rule_set,
    b.band,
    CASE
        WHEN agri_rate_acre IS NULL THEN NULL
        WHEN purpose = 'AGRICULTURAL' AND b.band <> '<=5g' THEN agri_rate_acre / 4046.86
        WHEN b.site_rate_pct IS NOT NULL AND site_rate_sqm IS NULL THEN NULL
        WHEN b.site_rate_pct IS NOT NULL
            THEN GREATEST(site_rate_sqm * b.site_rate_pct, agri_rate_acre / 4046.86)
        ELSE agri_rate_acre / 4046.86 * (1 + CASE purpose
            WHEN 'INDUSTRIAL'  THEN b.uplift_industrial
            WHEN 'RESIDENTIAL' THEN b.uplift_residential
            WHEN 'COMMERCIAL'  THEN b.uplift_commercial END)
    END                                          AS rate_per_sqm_before_uplifts,
    CASE
        WHEN road_class IN ('NH', 'BYPASS', 'RING_ROAD') THEN 0.50
        WHEN road_class = 'SH'                           THEN 0.35
        WHEN road_class IN ('MDR', 'ARTERIAL_80FT')      THEN 0.30
        ELSE 0
    END                                          AS road_uplift,
    CASE WHEN is_corner THEN 0.10 ELSE 0 END     AS corner_uplift,
    CASE WHEN is_unlisted_commercial_site THEN 0.50 ELSE 0 END AS commercial_uplift,
    b.statutory_rule_status
FROM v_annexure1_bands b
WHERE b.inside_municipal = inside_limits
  AND area_guntas > b.min_guntas
  AND (b.max_guntas IS NULL OR area_guntas <= b.max_guntas);

-- Per registered transaction: closing cost at CURRENT rates (not those on reg_date)
-- plus the Annexure-1 rule that applies. The base is the declared value only, because
-- guidance bands need a reviewed per-parcel match; treat the cost as a minimum.
-- Costs are NULL when jurisdiction_type is unknown.
CREATE OR REPLACE VIEW v_transaction_closing_cost AS
WITH tx AS (
    SELECT
        t.*,
        l.jurisdiction_type,
        ROUND(t.area_acres * 40, 4)              AS area_guntas,
        CASE
            WHEN l.district = 'Mandya'          THEN 'MANDYA_NON_BLR'
            WHEN l.district = 'Bengaluru Rural' THEN 'HOSKOTE_BLR_RURAL'
        END                                      AS annexure1_rule_set
    FROM registered_transactions t
    LEFT JOIN locations_crosswalk l USING (location_id)
)
SELECT
    t.txn_id,
    t.location_id,
    t.land_category,
    t.jurisdiction_type,
    t.declared_value_inr,
    'DECLARED_ONLY'                              AS base_value_basis,
    t.declared_value_inr * r.stamp_duty_rate     AS stamp_duty_inr,
    t.declared_value_inr * r.cess_rate           AS cess_inr,
    t.declared_value_inr * r.surcharge_rate      AS surcharge_inr,
    t.declared_value_inr * r.registration_rate   AS registration_fee_inr,
    t.declared_value_inr * r.total_rate          AS min_total_closing_cost_inr,
    t.area_guntas,
    t.annexure1_rule_set,
    b.band                                       AS annexure1_band,
    b.site_rate_pct                              AS annexure1_site_rate_pct,
    CASE t.annexure1_rule_set
        WHEN 'MANDYA_NON_BLR'    THEN 'VERIFIED_FROM_PDF_RECHECK_P3_VISUAL'
        WHEN 'HOSKOTE_BLR_RURAL' THEN 'PENDING_BLR_RURAL_ANNEXURE_1'
    END                                          AS statutory_rule_status,
    -- Soft prompt only: 12.5 guntas is not a verified rule for Bengaluru Rural.
    CASE WHEN t.annexure1_rule_set = 'HOSKOTE_BLR_RURAL'
         THEN t.area_guntas <= 12.5 ELSE FALSE
    END                                          AS needs_annexure1_check
FROM tx t
LEFT JOIN v_closing_cost_rates r USING (jurisdiction_type)
LEFT JOIN v_annexure1_bands b
    ON  b.rule_set = t.annexure1_rule_set
    AND b.inside_municipal = (t.jurisdiction_type <> 'GRAM_PANCHAYAT')
    AND t.area_guntas > b.min_guntas
    AND (b.max_guntas IS NULL OR t.area_guntas <= b.max_guntas)
    AND (t.land_category = 'DC_CONVERTED'
         OR (t.land_category = 'AGRICULTURAL' AND b.band = '<=5g'));

-- Priced land rows only: no apartments, villas or gazette headings.
CREATE OR REPLACE VIEW v_guidance_land AS
SELECT * EXCLUDE (raw_source_row)
FROM v_guidance_current
WHERE raw_rate_value IS NOT NULL
  AND land_category NOT IN ('APARTMENT_SBUA', 'VILLA_PLOT');

-- Legal checks each land category needs, from CLAUDE.md. check_name is a column of
-- parcel_legal_checks. The threshold is met only when every one of them is TRUE.
CREATE OR REPLACE VIEW v_legal_requirements AS
SELECT * FROM (VALUES
    ('AGRICULTURAL', 1, 'rtc_pahani_verified',         'Bhoomi RTC (Pahani)'),
    ('AGRICULTURAL', 2, 'mr_mutation_verified',        'Mutation Register'),
    ('AGRICULTURAL', 3, 'ptcl_scst_clear',             'PTCL / SC-ST grant clear'),
    ('AGRICULTURAL', 4, 'sketch_11e_phodi_verified',   '11E / Phodi / Akarbandh sketch'),
    ('AGRICULTURAL', 5, 'ec_post2004_clear',           'EC clear since Apr 2004'),
    ('DC_CONVERTED', 1, 'sec95_conversion_verified',   'Section 95 conversion order'),
    ('DC_CONVERTED', 2, 'alienation_sketch_verified',  'Alienation sketch'),
    ('DC_CONVERTED', 3, 'masterplan_zone_clear',       'Master-plan zone match'),
    ('DC_CONVERTED', 4, 'ec_post2004_clear',           'EC clear since Apr 2004'),
    ('GP_ESWATHU',   1, 'eswathu_form9_11b_verified',  'e-Swathu Form 9 and Form 11B'),
    ('GP_ESWATHU',   2, 'authority_sanction_verified', 'Planning-authority check (not an unapproved revenue layout)'),
    ('GP_ESWATHU',   3, 'ec_post2004_clear',           'EC clear since Apr 2004'),
    ('RERA_PLOTTED', 1, 'rera_verified',               'K-RERA registration and phase'),
    ('RERA_PLOTTED', 2, 'authority_sanction_verified', 'Layout sanction (HPA / STRR_LPA / BMRDA / DTCP / MUDA_MANDYA)'),
    ('RERA_PLOTTED', 3, 'ec_post2004_clear',           'EC and release certificate clear'),
    ('RERA_PLOTTED', 4, 'mca_spv_checked',             'Promoter MCA21 SPV and director check')
) t (land_category, step, check_name, label);
