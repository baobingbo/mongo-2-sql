SELECT * FROM users AS t WHERE 1=1 AND (EXISTS (SELECT 1 FROM JSON_EACH(t.tags) AS je WHERE je.value = 'a'))
