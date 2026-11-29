//! Reads a small ragnar-shaped schema from a real Postgres. Skipped unless KG_TEST_DSN names a database
//! where this test may create and drop a schema (CI points it at the integration job's Postgres).

use kg::source;

const SCHEMA: &str = "
CREATE TABLE index_state (repo text PRIMARY KEY, commit_sha text NOT NULL, embed_model text NOT NULL DEFAULT 'm',
  indexed_at timestamptz NOT NULL DEFAULT now(), fingerprint text NOT NULL DEFAULT '');
CREATE TABLE code_chunk (id bigserial PRIMARY KEY, repo text NOT NULL, path text NOT NULL, symbol text, language text NOT NULL,
  kind text NOT NULL DEFAULT 'code', start_line int NOT NULL, end_line int NOT NULL, content text NOT NULL);
CREATE TABLE code_symbol (id bigserial PRIMARY KEY, repo text NOT NULL, path text NOT NULL, symbol text NOT NULL, name text NOT NULL,
  node_type text NOT NULL, kind text NOT NULL, start_line int NOT NULL, end_line int NOT NULL);
CREATE TABLE code_edge (id bigserial PRIMARY KEY, repo text NOT NULL, path text NOT NULL, line int NOT NULL, src_symbol text NOT NULL,
  dst_name text NOT NULL, kind text NOT NULL);
INSERT INTO index_state (repo, commit_sha, fingerprint) VALUES ('cart', 'c1', 'f1'), ('shop', 's1', 'f2'), ('secret', 'x1', 'f3');
INSERT INTO code_chunk (repo, path, language, kind, start_line, end_line, content) VALUES
  ('cart', 'src/store/Redis.cs', 'csharp', 'code', 1, 20, 'x'), ('cart', 'src/store/Redis.cs', 'csharp', 'code', 21, 40, 'x'),
  ('cart', 'src/Program.cs', 'csharp', 'code', 1, 9, 'x'), ('cart', 'tests/RedisTests.cs', 'csharp', 'test', 1, 9, 'x'),
  ('cart', 'README.md', 'markdown', 'doc', 1, 5, 'x'),
  ('cart', 'src/store/Redis.cs', 'csharp', 'summary', 1, 40, E'// file: src/store/Redis.cs\\n// symbol: (file)\\nKeeps carts in Redis.'),
  ('shop', 'main.go', 'go', 'code', 1, 30, 'x'), ('shop', 'client.ts', 'typescript', 'code', 1, 30, 'x'),
  ('secret', 'hidden.go', 'go', 'code', 1, 3, 'x');
INSERT INTO code_symbol (repo, path, symbol, name, node_type, kind, start_line, end_line) VALUES
  ('cart', 'src/store/Redis.cs', 'Redis > Add', 'Add', 'method', 'code', 5, 9),
  ('cart', 'src/store/Redis.cs', 'Redis > Add', 'Add', 'method', 'code', 30, 35),
  ('cart', 'src/store/Redis.cs', 'Redis', 'Redis', 'class', 'code', 1, 40),
  ('cart', 'src/Program.cs', 'Main', 'Main', 'method', 'code', 1, 9),
  ('shop', 'main.go', 'checkout', 'checkout', 'function', 'code', 3, 20),
  ('secret', 'hidden.go', 'Add', 'Add', 'function', 'code', 1, 3);
INSERT INTO code_edge (repo, path, line, src_symbol, dst_name, kind) VALUES
  ('cart', 'src/Program.cs', 4, 'Main', 'redis', 'ref'), ('cart', 'src/Program.cs', 5, 'Main', 'add', 'ref'),
  ('cart', 'src/store/Redis.cs', 7, 'Redis > Add', 'dbo.Carts', 'sql_write'), ('cart', 'src/store/Redis.cs', 8, 'Redis > Add', 'carts', 'sql_read'),
  ('shop', 'main.go', 9, 'checkout', 'add', 'xref'), ('shop', 'client.ts', 9, 'x', 'add', 'xref');
";

#[tokio::test]
async fn reads_a_galaxy_and_the_bridges() {
    let Ok(dsn) = std::env::var("KG_TEST_DSN") else {
        eprintln!("KG_TEST_DSN is not set: skipped");
        return;
    };
    let schema = format!("kg_test_{}", std::process::id());
    let (admin, conn) = tokio_postgres::connect(&dsn, tokio_postgres::NoTls).await.unwrap();
    tokio::spawn(conn);
    admin
        .batch_execute(&format!("DROP SCHEMA IF EXISTS {schema} CASCADE; CREATE SCHEMA {schema}; SET search_path = {schema};"))
        .await
        .unwrap();
    admin.batch_execute(SCHEMA).await.unwrap();
    let sep = if dsn.contains('?') { '&' } else { '?' };
    let read_dsn = if dsn.starts_with("postgres") {
        format!("{dsn}{sep}options=-csearch_path%3D{schema}")
    } else {
        format!("{dsn} options=-csearch_path={schema}")
    };

    let result = async move {
        let mut c = source::connect(&read_dsn).await.unwrap();
        // the session is read-only, as for the MCP server
        assert!(c.batch_execute("CREATE TABLE nope (x int)").await.is_err());
        let (states, _lsn, (count, max)) = source::poll(&c).await.unwrap();
        assert_eq!(states.len(), 3);
        assert_eq!(count, 2);
        assert!(max > 0);
        assert!(source::wait_lsn(&c, "0/0", std::time::Duration::from_secs(1)).await.unwrap());

        let g = source::read_galaxy(&mut c, "cart", 2).await.unwrap().unwrap();
        assert_eq!(g.state.commit_sha, "c1");
        let paths: Vec<&str> = g.files.iter().map(|f| f.path.as_str()).collect();
        assert_eq!(
            paths,
            vec!["README.md", "src/Program.cs", "src/store/Redis.cs", "tests/RedisTests.cs"],
            "no summary chunk as a file"
        );
        let redis = g.files.iter().find(|f| f.path == "src/store/Redis.cs").unwrap();
        assert_eq!((redis.chunks, redis.dim), (2, false));
        assert_eq!(redis.summary.as_deref(), Some("Keeps carts in Redis."));
        assert!(g.files.iter().find(|f| f.path == "tests/RedisTests.cs").unwrap().dim);
        assert_eq!(g.systems[g.files[1].sys as usize], "src");
        assert_eq!(g.systems[redis.sys as usize], "src/store");
        let add = g.symbols.iter().find(|s| s.symbol == "Redis > Add").unwrap();
        assert_eq!(add.ranges, vec![[5, 9], [30, 35]], "one planet, two ranges");
        assert_eq!(g.symbols.len(), 3);
        let program = paths.iter().position(|p| *p == "src/Program.cs").unwrap() as u32;
        let store = paths.iter().position(|p| *p == "src/store/Redis.cs").unwrap() as u32;
        assert_eq!(g.edges, vec![[program, store, 0, 2]], "two references, one file pair");
        assert_eq!(g.tables.len(), 1);
        assert_eq!(
            (g.tables[0].name.as_str(), g.tables[0].aliases.clone(), g.tables[0].weight),
            ("carts", vec!["dbo.Carts".to_string()], 2)
        );
        assert!(source::read_galaxy(&mut c, "nobody", 2).await.unwrap().is_none());

        // a bridge only between visible repositories, and only inside one language family
        let visible = vec!["cart".to_string(), "shop".to_string()];
        let x = source::read_xrefs(&c, &visible).await.unwrap();
        assert!(x.is_empty(), "Go and TypeScript do not link to C#: {x:?}");
        let with_secret = vec!["shop".to_string(), "secret".to_string()];
        let x = source::read_xrefs(&c, &with_secret).await.unwrap();
        assert_eq!(x.len(), 1, "main.go (go) -> hidden.go (go); client.ts is another family");
        assert_eq!((x[0].src_path.as_str(), x[0].dst_repo.as_str()), ("main.go", "secret"));
        let only_shop = vec!["shop".to_string()];
        assert!(source::read_xrefs(&c, &only_shop).await.unwrap().is_empty(), "the other end is not visible");
    };
    // the schema goes away whatever the assertions said
    let outcome = tokio::spawn(result).await;
    admin.batch_execute(&format!("DROP SCHEMA {schema} CASCADE")).await.unwrap();
    if let Err(e) = outcome {
        std::panic::resume_unwind(e.into_panic());
    }
}
