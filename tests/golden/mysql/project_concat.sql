WITH cte_1 AS (SELECT CONCAT(t.name, ' says it''s hi') AS label FROM users AS t) SELECT * FROM cte_1 AS t
