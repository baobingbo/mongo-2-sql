WITH cte_1 AS (SELECT LTRIM((' ' || t.name)) AS l, RTRIM((t.name || ' ')) AS r FROM users AS t) SELECT * FROM cte_1 AS t
