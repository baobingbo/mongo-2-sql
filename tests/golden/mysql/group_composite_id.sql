WITH cte_1 AS (SELECT t.category AS cat, t.age AS age, COUNT(*) AS n FROM users AS t GROUP BY t.category, t.age) SELECT * FROM cte_1 AS t ORDER BY t.cat ASC, t.age ASC
