SELECT * FROM users AS t WHERE 1=1 AND (t.tags IS NOT NULL) AND (t.score IS NULL)
