-- Milestone 3 analytical views. Safe to re-run: views and macros only, no data.

-- Explicit corridor tags, one row per v_guidance_current row. A tag needs the corridor to be
-- named in the English or Kannada cell; nothing is inferred from geography.
-- raw_village_name and raw_kannada_name are the raw_source_row cells with line breaks joined.
-- Where the English cell is a known copy of another row (Sl. 823), only the Kannada is read.
CREATE OR REPLACE VIEW v_corridor_tags AS
WITH txt AS (
    SELECT
        gv_id, sro_name, raw_serial_no, location_id, land_category, survey_or_road_band,
        is_catchall_band,
        CASE WHEN review_reason LIKE '%english_cell_copied%' THEN '' ELSE COALESCE(raw_village_name, '') END AS en,
        COALESCE(raw_kannada_name, '') AS kn
    FROM v_guidance_current
), flags AS (
    SELECT
        * EXCLUDE (en, kn),
        regexp_matches(en, '(?i)\bN[.,]?\s?H[.]?\s*-?\s*4\b')
            OR regexp_matches(kn, 'gÁ¶ÖçÃAiÀÄ ºÉzÁÝj[^0-9]{0,8}4\s*(\)|ºÉ|$)')         AS nh4_nh75,
        regexp_matches(en, '(?i)\bN[.,]?\s?H[.]?\s*-?\s*207\b|\(207\)')
            OR regexp_matches(kn, 'gÁ¶ÖçÃAiÀÄ ºÉzÁÝj[^0-9]{0,8}207')                    AS nh207_strr,
        regexp_matches(en, '(?i)chennai\s+expres')                                       AS chennai_exp,
        regexp_matches(en, '(?i)\bS\.?\s?H\s*-?\s*35\b')                                 AS sh35,
        regexp_matches(en, '(?i)\bS\.?\s?H\s*-?\s*82\b')                                 AS sh82,
        regexp_matches(en, '(?i)\bS\.?\s?H\s*-?\s*95\b')                                 AS sh95,
        regexp_matches(en, '(?i)\bS\.?\s?H\s*-?\s*96\b')                                 AS sh96,
        regexp_matches(en, '(?i)\bmain\s+r(oa|ao)d\b') OR contains(kn, 'ªÀÄÄRå gÀ')      AS main_road,
        land_category = 'SITE_INDUSTRIAL' OR regexp_matches(en, '(?i)ind\w{0,2}us?trial') AS industrial,
        regexp_matches(en, '(?i)\b[NS][.,]?\s?H\b|high\s?way') OR contains(kn, 'ºÉzÁÝj') AS names_highway,
        regexp_matches(en, '(?i)\b(road|raod)\b')                                        AS names_road
    FROM txt
)
SELECT
    * EXCLUDE (names_highway, names_road),
    list_filter([
        CASE WHEN nh4_nh75    THEN 'NH4_NH75' END,
        CASE WHEN nh207_strr  THEN 'NH207_STRR' END,
        CASE WHEN chennai_exp THEN 'CHENNAI_EXP' END,
        CASE WHEN sh35        THEN 'SH35' END,
        CASE WHEN sh82        THEN 'SH82' END,
        CASE WHEN sh95        THEN 'SH95' END,
        CASE WHEN sh96        THEN 'SH96' END,
        CASE WHEN main_road   THEN 'MAIN_ROAD' END,
        CASE WHEN industrial  THEN 'INDUSTRIAL' END
    ], lambda x: x IS NOT NULL)                                                          AS corridor_tags,
    -- 'Dandupalya NH' and similar: a highway is named, but not which one.
    names_highway AND NOT (nh4_nh75 OR nh207_strr OR chennai_exp OR sh35 OR sh82 OR sh95 OR sh96)
                                                                                         AS highway_unnumbered,
    NOT is_catchall_band AND (names_highway OR names_road OR main_road)                  AS is_road_band
FROM flags;

-- One row per Hoskote village. Farmland is Rs lakh per acre, UNIT PROVISIONAL.
-- Site rates are the village's general rates, not those of named layouts.
-- has_review_flags ignores the farmland-unit flag, which every row carries.
CREATE OR REPLACE VIEW v_hoskote_village_matrix AS
WITH g AS (
    SELECT l.hobli, l.village_canonical, g.*, t.corridor_tags, t.highway_unnumbered, t.is_road_band
    FROM v_guidance_current g
    JOIN v_corridor_tags t USING (gv_id)
    JOIN locations_crosswalk l ON l.location_id = g.location_id
    WHERE g.sro_name = 'Hoskote' AND l.hobli <> 'Kasaba (Town)'
), m AS (
    SELECT
        location_id, hobli, village_canonical,
        max(raw_rate_value) FILTER (is_catchall_band AND land_category = 'AGRI_DRY')    AS base_dry_lakh_acre,
        max(raw_rate_value) FILTER (is_catchall_band AND land_category = 'AGRI_WET')    AS base_wet_lakh_acre,
        max(raw_rate_value) FILTER (is_catchall_band AND land_category = 'AGRI_GARDEN') AS base_garden_lakh_acre,
        max(raw_rate_value) FILTER (is_road_band AND land_category = 'AGRI_DRY')        AS max_road_dry_lakh_acre,
        max(raw_rate_value) FILTER (is_road_band AND land_category = 'AGRI_WET')        AS max_road_wet_lakh_acre,
        max(raw_rate_value) FILTER (is_road_band AND land_category = 'AGRI_GARDEN')     AS max_road_garden_lakh_acre,
        max(rate_per_sqft)  FILTER (is_catchall_band AND land_category = 'SITE_GRAMATANA') AS gramatana_site_sqft,
        max(rate_per_sqft)  FILTER (is_catchall_band AND land_category = 'SITE_APPROVED')  AS approved_site_sqft,
        list_sort(list_distinct(flatten(list(corridor_tags))))                          AS corridor_tags,
        bool_or(highway_unnumbered)                                                     AS has_unnumbered_highway,
        list_sort(list_distinct(list_filter(
            flatten(list(string_split(COALESCE(review_reason, ''), ';'))),
            lambda x: x <> '' AND x NOT LIKE 'farmland_unit_pending%')))                 AS review_reasons
    FROM g
    GROUP BY ALL
)
SELECT
    * EXCLUDE (review_reasons),
    100 * (max_road_dry_lakh_acre / base_dry_lakh_acre - 1)              AS road_uplift_pct,
    approved_site_sqft * 43560 / (base_dry_lakh_acre * 100000)           AS approved_site_to_dry_ratio,
    len(review_reasons) > 0                                              AS has_review_flags,
    review_reasons,
    TRUE                                                                 AS farmland_unit_provisional,
    list_filter([
        CASE WHEN base_dry_lakh_acre IS NULL     THEN 'base_dry' END,
        CASE WHEN max_road_dry_lakh_acre IS NULL THEN 'road_band' END,
        CASE WHEN gramatana_site_sqft IS NULL    THEN 'gramatana_site' END,
        CASE WHEN approved_site_sqft IS NULL     THEN 'approved_site' END
    ], lambda x: x IS NOT NULL)                                          AS missing_data
FROM m;

-- Project name -> comparable tokens: survey numbers, phase and block suffixes, filler words
-- and punctuation removed; spaced initials joined (V R -> VR).
CREATE OR REPLACE MACRO project_tokens(s) AS (
    list_filter(
        string_split_regex(trim(
            regexp_replace(regexp_replace(regexp_replace(regexp_replace(
            regexp_replace(regexp_replace(regexp_replace(regexp_replace(upper(s),
                'NEW ADDITION BY CVC', ' '),
                '\b(SSERVE|SERVE|SURVEY|SITE|SY|S)?\.?\s*NO\b.*$', ' '),
                '(\S\s*)\b(PHASE|BLOCK|PH\d).*$', '\1'),
                '\d+(/\w+)+', ' ', 'g'),
                '[^A-Z0-9]+', ' ', 'g'),
                '\s(\d+|II|III|IV)\s*$', ' '),
                '\b([A-Z]) ([A-Z])\b', '\1\2'),
                '\b([A-Z]{2}) ([A-Z])\b', '\1\2')
        ), '\s+'),
        lambda t: t <> '' AND t NOT IN (
            'LAYOUT', 'APARTMENT', 'APARTMENTS', 'APPARTMENT', 'VILLAGE', 'VILLA', 'PLOT', 'TOWN',
            'RESIDENCIAL', 'RESIDENTIAL', 'EXTENTION', 'EXTENCTION', 'EXTENSION', 'THE', 'BY', 'AND', 'NEW',
            'PROJECT', 'PROJECTS', 'PRAJECTS', 'PROPERTY', 'PROPERTIES', 'DEVELOPER', 'DEVELOPERS',
            'BUILDER', 'BUILDERS', 'PRIVATE', 'PVT', 'LIMITED', 'LTD', 'LLP', 'MS', 'OPC')
    )
);

-- 1 for equal words, else edit similarity; words under 4 letters must be equal, and
-- anything under 0.7 counts as different.
CREATE OR REPLACE MACRO token_similarity(a, b) AS (
    CASE
        WHEN a = b THEN 1.0
        WHEN least(length(a), length(b)) < 4 THEN 0.0
        WHEN 1 - damerau_levenshtein(a, b) / greatest(length(a), length(b)) >= 0.7
            THEN 1 - damerau_levenshtein(a, b) / greatest(length(a), length(b))
        ELSE 0.0
    END
);

-- Layouts and projects named in the Hoskote gazette. The row's own village name (in any close
-- spelling), and the town villages Dandupalya and Varadapura, are dropped from the tokens.
CREATE OR REPLACE VIEW v_hoskote_layouts AS
WITH named AS (
    SELECT
        g.location_id, l.hobli, l.village_canonical, g.raw_serial_no,
        any_value(trim(regexp_replace(g.survey_or_road_band, '[\s(]+$', ''))) AS layout_name,
        list_sort(list(DISTINCT g.land_category))                              AS land_categories,
        max(g.rate_per_sqft) FILTER (g.land_category LIKE 'SITE%')             AS site_rate_sqft
    FROM v_guidance_current g
    JOIN v_corridor_tags t USING (gv_id)
    JOIN locations_crosswalk l ON l.location_id = g.location_id
    WHERE g.sro_name = 'Hoskote' AND NOT g.is_catchall_band AND NOT t.is_road_band AND NOT t.industrial
    GROUP BY ALL
)
SELECT
    n.*,
    list_filter(project_tokens(layout_name), lambda t: NOT list_bool_or(list_transform(
            string_split_regex(upper(n.village_canonical || ' HOSKOTE DANDUPALYA VARADAPURA'), '[^A-Z]+'),
            lambda v: length(v) >= 5 AND token_similarity(v, t) >= 0.7))) AS tokens
FROM named n;

-- Gazette layout <-> K-RERA project, by name only: K-RERA has no village field, so even an
-- exact match does not prove the location. Scores under 0.70 are never returned.
--   EXACT_NORMALIZED       same name once spacing, phase and filler words are removed
--   PROJECT_PLUS_PROMOTER  all project words are in the layout name, the rest name the promoter
--   FUZZY_TOKENS           spelling-tolerant share of words in common
CREATE OR REPLACE VIEW v_hoskote_layout_rera_match AS
WITH r AS (
    SELECT *, project_tokens(project_name) AS ptokens, project_tokens(promoter_name) AS rtokens
    FROM rera_projects WHERE taluk = 'Hoskote'
), scored AS (
    SELECT
        a.*, r.* EXCLUDE (taluk, district),
        array_to_string(a.tokens, '') = array_to_string(r.ptokens, '') AS exact_name,
        (list_sum(list_transform(a.tokens, lambda x: list_max(list_transform(r.ptokens, lambda y: token_similarity(x, y)))))
       + list_sum(list_transform(r.ptokens, lambda y: list_max(list_transform(a.tokens, lambda x: token_similarity(x, y))))))
            / (len(a.tokens) + len(r.ptokens))                         AS token_score,
        list_bool_and(list_transform(r.ptokens, lambda y: list_contains(a.tokens, y)))
            AND len(a.tokens) > len(r.ptokens)
            AND list_bool_and(list_transform(
                list_filter(a.tokens, lambda x: NOT list_contains(r.ptokens, x)),
                lambda x: list_bool_or(list_transform(r.rtokens, lambda y: token_similarity(x, y) >= 0.7))
            ))                                                         AS plus_promoter
    FROM v_hoskote_layouts a CROSS JOIN r
    WHERE len(a.tokens) > 0 AND len(r.ptokens) > 0
), best AS (
    SELECT
        *,
        CASE WHEN exact_name THEN 'EXACT_NORMALIZED'
             WHEN plus_promoter THEN 'PROJECT_PLUS_PROMOTER'
             ELSE 'FUZZY_TOKENS' END                                   AS match_method,
        round(CASE WHEN exact_name THEN 1.0
                   WHEN plus_promoter THEN greatest(token_score, 0.9)
                   ELSE least(token_score, 0.99) END, 3)               AS match_score
    FROM scored
    WHERE exact_name OR plus_promoter OR token_score >= 0.70
    QUALIFY match_score = max(match_score) OVER (PARTITION BY raw_serial_no)
), reasons AS (
    SELECT
        *,
        count(*) OVER (PARTITION BY raw_serial_no)                     AS candidates,
        list_filter([
            CASE WHEN match_method <> 'EXACT_NORMALIZED' THEN 'name_not_identical' END,
            CASE WHEN regexp_matches(upper(project_name), '\S\s*\b(PHASE|BLOCK|PH\d)|[\s-](\d+|II|III|IV)\s*$')
                 THEN 'rera_name_has_phase_or_block' END,
            CASE WHEN count(*) OVER (PARTITION BY raw_serial_no) > 1 THEN 'several_registrations' END,
            CASE WHEN is_plotted = list_contains(land_categories, 'APARTMENT_SBUA') AND len(land_categories) = 1
                 THEN 'project_type_differs' END
        ], lambda x: x IS NOT NULL)                                    AS review_reasons
    FROM best
)
SELECT
    location_id, hobli, village_canonical, raw_serial_no, layout_name,
    array_to_string(land_categories, '+')                              AS gv_land_category,
    site_rate_sqft,
    rera_id, project_name, promoter_name, project_type,
    is_plotted                                                         AS rera_is_plotted,
    match_method, match_score, candidates,
    len(review_reasons) > 0                                            AS needs_manual_review,
    array_to_string(review_reasons, ';')                               AS review_reason,
    status,
    revised_completion_date > original_completion_date                 AS extended,
    delay_months,
    revised_completion_date,
    revised_completion_date < raw_source_date
        AND NOT COALESCE(revised_completion_date > original_completion_date, FALSE) AS past_due_unextended,
    -- TRUE also for extended projects whose extended date is over.
    revised_completion_date < raw_source_date                          AS latest_date_passed,
    raw_source_date
FROM reasons;

-- Land only: drops gazette rows that price just an apartment, and K-RERA projects that are not
-- plotted. Mixed Development stays in, marked by rera_land_basis, because part of it may be flats.
CREATE OR REPLACE VIEW v_hoskote_plotted_rera_match AS
SELECT
    *,
    CASE WHEN rera_is_plotted THEN 'PLOTTED' ELSE 'MIXED_CHECK_PLOT_SHARE' END AS rera_land_basis
FROM v_hoskote_layout_rera_match
WHERE gv_land_category <> 'APARTMENT_SBUA'
  AND (rera_is_plotted OR project_type ILIKE 'mixed%');

-- Farmland asking prices against the village's 2023-24 dry rates (farmland unit still provisional).
-- Asking is a ceiling and guidance a floor: a low multiple is a lead to check, not a bargain.
-- Rows without a village match stay in, with NULL rates.
CREATE OR REPLACE VIEW v_asking_vs_guidance AS
SELECT
    COALESCE(m.village_canonical, a.raw_location)               AS village_canonical,
    m.hobli,
    a.area_acres,
    a.price_per_acre / 1e7                                      AS implied_cr_per_acre,
    m.base_dry_lakh_acre                                        AS base_dry_lakh,
    m.max_road_dry_lakh_acre                                    AS max_road_dry_lakh,
    a.price_per_acre / 1e5 / m.base_dry_lakh_acre               AS ask_to_base_multiple,
    a.price_per_acre / 1e5 / m.max_road_dry_lakh_acre           AS ask_to_road_multiple,
    a.road_width_ft,
    a.is_outlier,
    a.notes,
    a.listing_id
FROM asking_prices a
LEFT JOIN v_hoskote_village_matrix m USING (location_id)
WHERE a.land_category = 'AGRICULTURAL';

-- Mandya municipal wards, including an empty row for Ward 8.
CREATE OR REPLACE VIEW v_mandya_ward_summary AS
SELECT
    w.ward_no,
    count(g.raw_rate_value)                              AS priced_rows,
    min(g.rate_per_sqft)                                 AS min_rate_sqft,
    median(g.rate_per_sqft)                              AS median_rate_sqft,
    max(g.rate_per_sqft)                                 AS max_rate_sqft,
    count(*) FILTER (g.needs_manual_review)              AS flagged_rows,
    CASE WHEN count(g.gv_id) = 0
         THEN 'Absent in source: the gazette skips Sl. 550-648' END AS source_note
FROM (SELECT unnest(range(1, 36)) AS ward_no) w
LEFT JOIN v_guidance_current g ON g.sro_name = 'Mandya' AND g.ward_or_hobli = 'Ward ' || w.ward_no
GROUP BY 1;

-- One row per Mandya city ward, with an empty row for Ward 8. The gazette prints a single site
-- rate per road (SITE_MUNICIPAL), shown here as the approved-site rate, and NO commercial rate.
-- est_commercial_* is therefore derived: the site rate plus the Annexure-1 uplift for unlisted
-- commercial sites, without roads in an industrial area, which that uplift does not cover.
-- K-RERA gives no village, so a match is by name only: every word of the project name must be in
-- the road's name, and roads named after a cinema, school or slum do not count.
CREATE OR REPLACE VIEW v_mandya_ward_matrix AS
WITH g AS (
    SELECT g.*, t.industrial, project_tokens(g.survey_or_road_band) AS tokens
    FROM v_guidance_current g
    JOIN v_corridor_tags t USING (gv_id)
    WHERE g.sro_name = 'Mandya'
), stats AS (
    SELECT
        ward_or_hobli, location_id,
        min(raw_rate_value)                                             AS min_site_sqm,
        median(raw_rate_value)                                          AS median_site_sqm,
        max(raw_rate_value)                                             AS max_site_sqm,
        min(rate_per_sqft)                                              AS min_site_sqft,
        median(rate_per_sqft)                                           AS median_site_sqft,
        max(rate_per_sqft)                                              AS max_site_sqft,
        min(rate_per_sqft) FILTER (NOT industrial)                      AS min_non_industrial,
        median(rate_per_sqft) FILTER (NOT industrial)                   AS median_non_industrial,
        max(rate_per_sqft) FILTER (NOT industrial)                      AS max_non_industrial,
        count(raw_rate_value) FILTER (industrial)                       AS industrial_rows
    FROM g GROUP BY ALL
), rera AS (
    SELECT rera_id, project_name, project_tokens(project_name) AS ptokens
    FROM rera_projects WHERE district = 'Mandya' AND taluk = 'Mandya' AND is_plotted
), matched AS (
    SELECT g.ward_or_hobli, list_sort(list(DISTINCT r.project_name || ' [' || r.rera_id || ']')) AS projects
    FROM g JOIN rera r
      ON len(r.ptokens) > 0 AND len(g.tokens) > 0
     AND NOT regexp_matches(g.survey_or_road_band, '(?i)talkis|talkies|theat|school|slum')
     AND list_bool_and(list_transform(r.ptokens,
            lambda p: list_bool_or(list_transform(g.tokens, lambda b: token_similarity(p, b) >= 0.7))))
    GROUP BY 1
), uplift AS (
    SELECT 1 + commercial_uplift AS factor
    FROM annexure1_mandya(1, TRUE, NULL, NULL, 'COMMERCIAL', NULL, FALSE, TRUE)
)
SELECT
    w.ward_no,
    s.location_id,
    w.priced_rows,
    s.min_site_sqm, s.median_site_sqm, s.max_site_sqm,
    s.min_site_sqft, s.median_site_sqft, s.max_site_sqft,
    s.min_non_industrial * u.factor                                     AS est_commercial_min_sqft,
    s.median_non_industrial * u.factor                                  AS est_commercial_median_sqft,
    s.max_non_industrial * u.factor                                     AS est_commercial_max_sqft,
    CASE WHEN s.min_non_industrial IS NOT NULL
         THEN 'DERIVED_ANNEXURE1_UPLIFT_NOT_IN_GAZETTE_TABLE' END       AS commercial_basis,
    COALESCE(s.industrial_rows, 0)                                      AS industrial_rows,
    COALESCE(len(m.projects), 0)                                        AS rera_plotted_matches,
    COALESCE(m.projects, []::VARCHAR[])                                 AS rera_projects_by_name,
    (SELECT count(*) FROM rera)                                         AS rera_plotted_in_taluk,
    w.flagged_rows,
    w.source_note
FROM v_mandya_ward_summary w
CROSS JOIN uplift u
LEFT JOIN stats s ON s.ward_or_hobli = 'Ward ' || w.ward_no
LEFT JOIN matched m ON m.ward_or_hobli = s.ward_or_hobli;

-- Mandya plot asking prices (every category but farmland) against the ward's site rates.
-- Asking is a ceiling and guidance a floor: a low multiple is a lead to check, not a bargain.
-- Rows without a ward match stay in, with NULL rates. Annexure-1 area bands are not applied.
-- 180 days is STALE_DAYS in pipelines/landdb.py; age uses the same date rule as ASKING_DATE.
CREATE OR REPLACE VIEW v_mandya_asking_vs_guidance AS
SELECT
    a.listing_id,
    m.ward_no,
    COALESCE(l.village_canonical, a.raw_location)                       AS place,
    a.land_category,
    a.survey_or_project,
    a.area_sqft,
    a.asking_price_inr,
    a.price_per_sqft                                                    AS ask_sqft,
    m.min_site_sqft, m.median_site_sqft, m.max_site_sqft,
    a.price_per_sqft / m.median_site_sqft                               AS ask_to_median_multiple,
    a.price_per_sqft / m.max_site_sqft                                  AS ask_to_max_multiple,
    a.listing_date,
    a.captured_date,
    current_date - COALESCE(a.listing_date, a.captured_date)            AS age_days,
    CASE WHEN current_date - COALESCE(a.listing_date, a.captured_date) > 180 THEN 'STALE'
         WHEN a.listing_date IS NOT NULL THEN 'FRESH'
         ELSE 'AGE UNKNOWN' END                                         AS age_status,
    a.is_outlier,
    'LOW'                                                               AS confidence,
    a.source,
    a.notes
FROM asking_prices a
LEFT JOIN locations_crosswalk l USING (location_id)
LEFT JOIN v_mandya_ward_matrix m USING (location_id)
WHERE a.land_category <> 'AGRICULTURAL'
  AND COALESCE(l.taluk, trim(split_part(a.raw_location, '|', 2))) ILIKE 'mandya';
