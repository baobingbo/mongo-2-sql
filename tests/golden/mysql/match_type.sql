SELECT * FROM users AS t WHERE 1=1 AND (t.score REGEXP '^-?[0-9]+(\.[0-9]+)?$')
