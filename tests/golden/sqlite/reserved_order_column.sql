WITH cte_1 AS (SELECT t.name AS name, "t"."order" AS ord FROM users AS t WHERE 1=1 AND ("t"."order" > 3) ORDER BY "t"."order" DESC) SELECT * FROM cte_1 AS t
