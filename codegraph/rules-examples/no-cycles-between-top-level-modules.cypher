// two Maven modules must not depend on each other (main code only)
MATCH (a:Type {isTest: false})-[:DEPENDS_ON]->(b:Type {isTest: false})
WHERE a.artifact < b.artifact
WITH a.artifact AS m1, b.artifact AS m2, count(*) AS forward
MATCH (c:Type {isTest: false, artifact: m2})-[:DEPENDS_ON]->(d:Type {isTest: false, artifact: m1})
RETURN m1, m2, forward, count(*) AS backward ORDER BY forward + backward DESC LIMIT 50
