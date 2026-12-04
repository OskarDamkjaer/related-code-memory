// kernel-api must not import org.neo4j.kernel.impl.* types that live in another module
MATCH (f:File {artifact: 'neo4j-kernel-api', isTest: false})-[:IMPORTS]->(t:Type)
WHERE t.package STARTS WITH 'org.neo4j.kernel.impl' AND t.artifact <> 'neo4j-kernel-api'
RETURN f.path AS file, t.fqn AS imports, t.artifact AS definedIn
ORDER BY file
