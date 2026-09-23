INSERT INTO providers VALUES
  ('dr_ruiz',   'Dr. Elena Ruiz',    'general and cosmetic'),
  ('dr_okafor', 'Dr. Samuel Okafor', 'general and pediatric');

INSERT INTO insurance_plans VALUES
  ('Delta Dental', TRUE), ('MetLife', TRUE), ('Cigna', TRUE), ('Aetna', TRUE), ('Humana', FALSE);

INSERT INTO patients VALUES
  ('pat_dana',   '+14155550101', 'Dana',   'Whitfield', '1988-04-12', 'Delta Dental', 'active'),
  ('pat_marcus', '+14155550102', 'Marcus', 'Lee',       '1975-11-30', 'MetLife',      'active'),
  ('pat_priya',  '+14155550103', 'Priya',  'Nair',      '1992-07-08', 'Humana',       'active'),
  ('pat_owen',   '+14155550104', 'Owen',   'Castillo',  '1969-02-19', NULL,           'balance_hold');

-- Slots relative to seed time: the next two business days are full, then availability opens.
INSERT INTO slots (slot_id, provider_id, starts_at, duration_min, is_booked)
SELECT
  'slot_' || p.provider_id || '_' || to_char(d, 'YYYYMMDD') || '_' || h,
  p.provider_id,
  (d + make_interval(hours => h))::timestamptz,
  60,
  (d < current_date + 3)
FROM providers p
CROSS JOIN generate_series(current_date + 1, current_date + 14, interval '1 day') AS d
CROSS JOIN unnest(ARRAY[8, 9, 10, 11, 13, 14, 15, 16]) AS h
WHERE extract(dow FROM d) <> 0
  AND NOT (extract(dow FROM d) = 6 AND h > 12);

INSERT INTO appointments VALUES
  ('apt_dana_1',   'pat_dana',   (SELECT slot_id FROM slots WHERE provider_id = 'dr_ruiz'   AND is_booked ORDER BY starts_at LIMIT 1 OFFSET 3), 'cleaning and exam', 'booked', now()),
  ('apt_marcus_1', 'pat_marcus', (SELECT slot_id FROM slots WHERE provider_id = 'dr_okafor' AND is_booked ORDER BY starts_at LIMIT 1),          'filling',           'booked', now());
