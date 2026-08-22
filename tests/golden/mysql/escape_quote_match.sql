WITH cte_1 AS (SELECT CONCAT('Hi ', t.name, ' - it''s go time') AS greet FROM users AS t WHERE 1=1 AND (t.name = 'O''Brien')) SELECT * FROM cte_1 AS t
