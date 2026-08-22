SELECT * FROM users AS t WHERE 1=1 AND ((t.tags::jsonb @> to_jsonb('a')))
