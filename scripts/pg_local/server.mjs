import { PGlite } from "@electric-sql/pglite";
import { uuid_ossp } from "@electric-sql/pglite/contrib/uuid_ossp";
import { PGLiteSocketServer } from "@electric-sql/pglite-socket";
import fs from "node:fs";
import path from "node:path";

const dataDir = process.env.PGLITE_DATA_DIR || path.resolve(process.cwd(), "../../.pgdata");
const migrationsDir = path.resolve(process.cwd(), "../../frontend/prisma/migrations");
const port = Number(process.env.PGPORT || 5432);
const host = process.env.PGHOST || "127.0.0.1";

const db = await PGlite.create({
  dataDir,
  extensions: { uuid_ossp },
});
await db.exec('CREATE EXTENSION IF NOT EXISTS "uuid-ossp";');
await db.exec(`
  CREATE TABLE IF NOT EXISTS _local_applied_migrations (
    name TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ DEFAULT NOW()
  );
`);

if (fs.existsSync(migrationsDir)) {
  const dirs = fs.readdirSync(migrationsDir).sort();
  for (const dir of dirs) {
    const sqlPath = path.join(migrationsDir, dir, "migration.sql");
    if (!fs.existsSync(sqlPath)) continue;
    const existing = await db.query(
      "SELECT 1 FROM _local_applied_migrations WHERE name = $1",
      [dir],
    );
    if (existing.rows.length > 0) continue;
    const sql = fs.readFileSync(sqlPath, "utf8");
    await db.exec(sql);
    await db.query("INSERT INTO _local_applied_migrations (name) VALUES ($1)", [dir]);
    console.log(`Applied migration: ${dir}`);
  }
}

const server = new PGLiteSocketServer({ db, port, host });
process.on("unhandledRejection", (err) => {
  console.error("Unhandled rejection in pg_local:", err);
});
await server.start();
console.log(`Local PostgreSQL (PGlite) listening on ${host}:${port} (data: ${dataDir})`);
