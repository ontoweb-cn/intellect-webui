# SPARQL 高级查询示例

以下查询可直接粘贴到 Graph Overview 的「高级查询 (SPARQL)」文本框中执行。

---

## 1. 查询所有类及其子类关系

```sparql
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
SELECT ?class ?label ?parent ?parentLabel
WHERE {
  ?class a owl:Class .
  OPTIONAL { ?class rdfs:label ?label }
  OPTIONAL {
    ?class rdfs:subClassOf ?parent .
    ?parent rdfs:label ?parentLabel
  }
}
ORDER BY ?label
```

## 2. 查询所有 Individual 及其类型

```sparql
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?individual ?label ?type ?typeLabel
WHERE {
  ?individual a ?type .
  ?type a <http://www.w3.org/2002/07/owl#Class> .
  OPTIONAL { ?individual rdfs:label ?label }
  OPTIONAL { ?type rdfs:label ?typeLabel }
}
ORDER BY ?label
```

## 3. 查询某类的所有属性（通过 domain）

```sparql
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
SELECT ?property ?label ?range ?rangeLabel
WHERE {
  ?property rdfs:domain <http://intellect.local/kg/personal/test/schema-kg/Animal> .
  ?property rdfs:label ?label .
  OPTIONAL {
    ?property rdfs:range ?range .
    OPTIONAL { ?range rdfs:label ?rangeLabel }
  }
}
ORDER BY ?label
```

## 4. 查询有父亲的 Individual（带属性值）

```sparql
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX ex: <http://intellect.local/kg/personal/test/schema-kg/>
SELECT ?child ?childLabel ?parent ?parentLabel
WHERE {
  ?child ex:hasParent ?parent .
  OPTIONAL { ?child rdfs:label ?childLabel }
  OPTIONAL { ?parent rdfs:label ?parentLabel }
}
```

## 5. 统计每个类的实例数量

```sparql
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
SELECT ?class ?label (COUNT(?individual) AS ?instanceCount)
WHERE {
  ?class a owl:Class .
  OPTIONAL { ?class rdfs:label ?label }
  OPTIONAL { ?individual a ?class }
}
GROUP BY ?class ?label
ORDER BY DESC(?instanceCount)
```
