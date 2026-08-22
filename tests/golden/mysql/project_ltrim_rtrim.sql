WITH cte_1 AS (SELECT LTRIM(CONCAT(' ', t.name)) AS l, RTRIM(CONCAT(t.name, ' ')) AS r FROM users AS t) SELECT * FROM cte_1 AS t
