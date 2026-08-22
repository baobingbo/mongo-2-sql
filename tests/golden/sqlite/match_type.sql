SELECT * FROM users AS t WHERE 1=1 AND (TYPEOF(t.score) IN ('integer', 'real'))
