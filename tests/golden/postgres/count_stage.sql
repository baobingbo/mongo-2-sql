WITH cte_1 AS (SELECT COUNT(*) AS total FROM users AS t WHERE 1=1 AND (t.age >= 18)) SELECT * FROM cte_1 AS t
