SELECT * FROM users AS t WHERE 1=1 AND (pg_typeof(t.score) IN ('integer'::regtype, 'bigint'::regtype, 'numeric'::regtype, 'real'::regtype, 'double precision'::regtype))
