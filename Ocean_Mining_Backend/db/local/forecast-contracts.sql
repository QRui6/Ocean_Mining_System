-- 写入 5 个合同区、5 个预报区域，并绑定现有锚点站
BEGIN;

INSERT INTO mining_contracts (area_id, area_name, sponsor, mineral, ocean, boundary, area_km2, is_active)
SELECT t.area_id, v.area_name, t.sponsor, t.mineral, v.ocean, ST_Multi(t.g), t.km2, true
FROM (
    SELECT area_id,
           min(sponsor) AS sponsor,
           min(mineral) AS mineral,
           ST_Union(ST_MakeValid(geometry)) AS g,
           sum(area_km2) AS km2
    FROM mining_areas
    WHERE area_id IN ('BPHDCPMN1','COMRACRFC1','COMRAPMN1','CMMPMN1','COMRAPMS1')
    GROUP BY area_id
) t
JOIN (VALUES
    ('BPHDCPMN1', '北京先驱 · 西太平洋结核区',   '西太平洋'),
    ('COMRACRFC1','大洋协会 · 西太平洋富钴结壳区','西太平洋'),
    ('COMRAPMN1', '大洋协会 · CCZ 结核区',       '太平洋 (CCZ)'),
    ('CMMPMN1',   '中国五矿 · CCZ 结核区',       '太平洋 (CCZ)'),
    ('COMRAPMS1', '大洋协会 · 西南印度洋硫化物区','西南印度洋')
) v(area_id, area_name, ocean) ON v.area_id = t.area_id
ON CONFLICT (area_id) DO UPDATE
SET area_name = EXCLUDED.area_name,
    sponsor = EXCLUDED.sponsor,
    mineral = EXCLUDED.mineral,
    ocean = EXCLUDED.ocean,
    boundary = EXCLUDED.boundary,
    area_km2 = EXCLUDED.area_km2;

INSERT INTO mining_regions
    (region_code, region_name, center_lng, center_lat, boundary_polygon, geometry, is_active, contract_id)
SELECT area_id, area_name,
       ST_X(ST_Centroid(boundary)), ST_Y(ST_Centroid(boundary)),
       ST_AsGeoJSON(boundary)::jsonb, boundary, false, area_id
FROM mining_contracts
ON CONFLICT (region_code) DO UPDATE
SET region_name = EXCLUDED.region_name,
    center_lng = EXCLUDED.center_lng,
    center_lat = EXCLUDED.center_lat,
    boundary_polygon = EXCLUDED.boundary_polygon,
    geometry = EXCLUDED.geometry,
    contract_id = EXCLUDED.contract_id;

UPDATE forecast_sites s
SET contract_id = s.site_code
WHERE s.site_code IN (SELECT area_id FROM mining_contracts);

COMMIT;
