-- Hoskote guidance values, 2017-18 (secondary copy) against 2023-24 (official gazette).
-- Safe to re-run: views only. History and context, never an input to valuation.
--
-- CAGR uses 6 years, the gap between the two financial years. The assumed start dates
-- (2017-04-01, provisional, and 2023-10-01) are 6.5 years apart, which would make it slightly lower.
-- Farmland is Rs lakh per acre: printed in the 2017-18 copy, provisional for 2023-24.

CREATE OR REPLACE MACRO pct_change(old_value, new_value) AS 100 * (new_value / old_value - 1);
CREATE OR REPLACE MACRO cagr_6yr(old_value, new_value) AS 100 * (pow(new_value / old_value, 1 / 6.0) - 1);

-- One row per village, from its general ("base") rows. Road rates are the highest road-attached dry
-- rate in each year; the 2023-24 gazette lists more roads, so part of a road change can be a new band.
-- review_reasons leaves out the flags that every row of a source carries.
CREATE OR REPLACE VIEW v_hoskote_gv_velocity AS
WITH g AS (
    SELECT
        l.hobli, l.village_canonical, g.*, t.corridor_tags AS tags,
        g.fiscal_year = '2023-24' AND g.source_tier = 'OFFICIAL_GAZETTE'     AS is_new,
        g.fiscal_year = '2017-18'                                             AS is_old,
        CASE WHEN g.fiscal_year = '2017-18'
             THEN NOT g.is_catchall_band AND (regexp_matches(g.survey_or_road_band, '(?i)roa\s?d|\bN\.?\s*H\b|\bNH\s*\d')
                                              OR g.review_reason LIKE '%road_name_missing%')
             ELSE t.is_road_band END                                          AS is_road
    FROM guidance_values g
    JOIN locations_crosswalk l USING (location_id)
    LEFT JOIN v_corridor_tags t USING (gv_id)          -- current gazette rows only
    WHERE g.sro_name = 'Hoskote' AND l.hobli <> 'Kasaba (Town)'
), v AS (
    SELECT
        location_id, hobli, village_canonical,
        max(raw_rate_value) FILTER (is_old AND is_catchall_band AND land_category = 'AGRI_DRY')      AS dry_2017_lakh,
        max(raw_rate_value) FILTER (is_new AND is_catchall_band AND land_category = 'AGRI_DRY')      AS dry_2023_lakh,
        max(raw_rate_value) FILTER (is_old AND is_road AND land_category = 'AGRI_DRY')               AS road_dry_2017_lakh,
        max(raw_rate_value) FILTER (is_new AND is_road AND land_category = 'AGRI_DRY')               AS road_dry_2023_lakh,
        max(rate_per_sqft) FILTER (is_old AND is_catchall_band AND land_category = 'SITE_APPROVED')  AS approved_site_2017_sqft,
        max(rate_per_sqft) FILTER (is_new AND is_catchall_band AND land_category = 'SITE_APPROVED')  AS approved_site_2023_sqft,
        max(rate_per_sqft) FILTER (is_old AND is_catchall_band AND land_category = 'SITE_GRAMATANA') AS gramatana_2017_sqft,
        max(rate_per_sqft) FILTER (is_new AND is_catchall_band AND land_category = 'SITE_GRAMATANA') AS gramatana_2023_sqft,
        COALESCE(list_sort(list_distinct(flatten(list(tags) FILTER (tags IS NOT NULL)))), [])         AS corridor_tags,
        list_sort(list_distinct(list_transform(list_filter(
            flatten(list(list_transform(string_split(COALESCE(review_reason, ''), ';'),
                                        lambda x: {'fy': fiscal_year, 'r': x}))),
            lambda s: s.r <> '' AND s.r NOT LIKE 'farmland_unit_pending%'
                AND s.r NOT IN ('secondary_copy_exact_effective_date_unverified', 'hobli_inferred_from_row_order')),
            lambda s: s.fy || ' ' || s.r)))                                                           AS review_reasons
    FROM g
    WHERE is_old OR is_new
    GROUP BY ALL
), c AS (
    SELECT
        *,
        pct_change(dry_2017_lakh, dry_2023_lakh)                       AS dry_pct_change,
        cagr_6yr(dry_2017_lakh, dry_2023_lakh)                         AS dry_cagr_6yr,
        pct_change(road_dry_2017_lakh, road_dry_2023_lakh)             AS road_dry_pct_change,
        pct_change(approved_site_2017_sqft, approved_site_2023_sqft)   AS approved_site_pct_change,
        cagr_6yr(approved_site_2017_sqft, approved_site_2023_sqft)     AS approved_site_cagr_6yr,
        pct_change(gramatana_2017_sqft, gramatana_2023_sqft)           AS gramatana_pct_change
    FROM v
), h AS (
    SELECT *, median(dry_pct_change) OVER (PARTITION BY hobli) AS hobli_median_dry_pct_change FROM c
)
SELECT
    location_id, hobli, village_canonical,
    dry_2017_lakh, dry_2023_lakh, dry_pct_change, dry_cagr_6yr,
    road_dry_2017_lakh, road_dry_2023_lakh, road_dry_pct_change,
    approved_site_2017_sqft, approved_site_2023_sqft, approved_site_pct_change, approved_site_cagr_6yr,
    gramatana_2017_sqft, gramatana_2023_sqft, gramatana_pct_change,
    -- Percentage points. Above zero: farmland rose faster than approved sites.
    dry_pct_change - approved_site_pct_change                          AS asymmetry_gap_pct,
    hobli_median_dry_pct_change,
    dry_pct_change - hobli_median_dry_pct_change                       AS vs_hobli_median_pct,
    corridor_tags,
    len(review_reasons) > 0                                            AS has_review_flags,
    review_reasons
FROM h;

-- Medians of the village figures above, flagged villages included.
CREATE OR REPLACE VIEW v_hoskote_hobli_velocity AS
SELECT
    hobli,
    count(dry_pct_change)                                              AS matched_villages,
    count(*) FILTER (has_review_flags)                                 AS flagged_villages,
    median(dry_pct_change)                                             AS median_dry_pct_change,
    median(dry_cagr_6yr)                                               AS median_dry_cagr_6yr,
    count(road_dry_pct_change)                                         AS road_villages,
    median(road_dry_pct_change)                                        AS median_road_dry_pct_change,
    median(cagr_6yr(road_dry_2017_lakh, road_dry_2023_lakh))           AS median_road_dry_cagr_6yr,
    median(gramatana_pct_change)                                       AS median_gramatana_pct_change,
    median(cagr_6yr(gramatana_2017_sqft, gramatana_2023_sqft))         AS median_gramatana_cagr_6yr,
    median(approved_site_pct_change)                                   AS median_approved_site_pct_change,
    median(approved_site_cagr_6yr)                                     AS median_approved_site_cagr_6yr
FROM v_hoskote_gv_velocity
GROUP BY hobli;
