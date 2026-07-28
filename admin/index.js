const express = require('express');
const session = require('express-session');
const os = require('os');
const { Pool } = require('pg');

const app = express();
const port = process.env.PORT || 3000;

// Credentials for the admin portal. Defaults match the acceptance criteria
// (user "admin" / password "password") but can be overridden via the environment.
const adminUser = process.env.ADMIN_USER || 'admin';
const adminPassword = process.env.ADMIN_PASSWORD || 'password';

// The order history is persisted in PostgreSQL. The pg Pool automatically reads
// the standard PG* environment variables (PGHOST, PGPORT, PGUSER, PGPASSWORD,
// PGDATABASE) so the connection is configured entirely through the Helm chart.
const pool = new Pool();

const STATUS_RANK = { placed: 1, prepared: 2, picked_up: 3 };

// the values for the template, kept consistent with the rest of the shop
const branding = {
  title: 'The Oktaco Shop - Admin',
  logo: '/oktaco.png',
  emoji: '🌮'
};

app.set('view engine', 'ejs');
app.use(express.json());
app.use(express.urlencoded({ extended: true }));
app.use(express.static('public'));

app.use(session({
  secret: process.env.SESSION_SECRET || 'oktaco-admin-secret',
  resave: false,
  saveUninitialized: false,
  cookie: { httpOnly: true, sameSite: 'lax' }
}));

// Make sure the orders table exists. Retries because the database might not be
// ready yet when the admin service starts up.
async function initDb() {
  const createTable = `
    CREATE TABLE IF NOT EXISTS orders (
      order_id     TEXT PRIMARY KEY,
      items        JSONB NOT NULL DEFAULT '[]'::jsonb,
      status       TEXT NOT NULL DEFAULT 'placed',
      placed_at    TIMESTAMPTZ,
      prepared_at  TIMESTAMPTZ,
      picked_up_at TIMESTAMPTZ,
      updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    );`;

  for (let attempt = 1; ; attempt++) {
    try {
      await pool.query(createTable);
      console.log('order history table is ready 🗄️');
      return;
    } catch (error) {
      console.error(`failed to initialize the database (attempt ${attempt}): ${error.message}`);
      await new Promise(resolve => setTimeout(resolve, 3000));
    }
  }
}

function requireAuth(req, res, next) {
  if (req.session && req.session.authenticated) {
    return next();
  }
  return res.redirect('/login');
}

app.get('/healthz', function (req, res) {
  res.json({ status: '200', hostname: os.hostname() });
});

// Internal endpoint used by the kitchen and check microservices to report the
// status of an order as it moves through the shop. Not behind authentication so
// the other services can reach it in-cluster.
app.post('/api/orders', async (req, res) => {
  const { orderId, status } = req.body;
  const rawItems = req.body.items;

  if (!orderId || !status) {
    return res.status(400).json({ error: 'orderId and status are required' });
  }

  if (!Object.prototype.hasOwnProperty.call(STATUS_RANK, status)) {
    return res.status(400).json({ error: `invalid status: ${status}` });
  }

  // Normalize the items to a plain list of names regardless of whether the
  // caller sends strings or {name, ready} objects.
  const items = Array.isArray(rawItems)
    ? rawItems.map(i => (typeof i === 'string' ? i : (i && i.name ? i.name : String(i))))
    : [];

  const upsert = `
    INSERT INTO orders (order_id, items, status, placed_at, prepared_at, picked_up_at, updated_at)
    VALUES (
      $1, $2::jsonb, $3,
      CASE WHEN $3 = 'placed'    THEN now() END,
      CASE WHEN $3 = 'prepared'  THEN now() END,
      CASE WHEN $3 = 'picked_up' THEN now() END,
      now()
    )
    ON CONFLICT (order_id) DO UPDATE SET
      items = CASE WHEN EXCLUDED.items = '[]'::jsonb THEN orders.items ELSE EXCLUDED.items END,
      placed_at    = COALESCE(orders.placed_at, EXCLUDED.placed_at),
      prepared_at  = COALESCE(orders.prepared_at, EXCLUDED.prepared_at),
      picked_up_at = COALESCE(orders.picked_up_at, EXCLUDED.picked_up_at),
      status = CASE
        WHEN (CASE EXCLUDED.status WHEN 'placed' THEN 1 WHEN 'prepared' THEN 2 WHEN 'picked_up' THEN 3 ELSE 0 END)
           > (CASE orders.status   WHEN 'placed' THEN 1 WHEN 'prepared' THEN 2 WHEN 'picked_up' THEN 3 ELSE 0 END)
        THEN EXCLUDED.status ELSE orders.status END,
      updated_at = now();`;

  try {
    await pool.query(upsert, [orderId, JSON.stringify(items), status]);
    console.log(`recorded order ${orderId} as ${status} 📝`);
    res.sendStatus(200);
  } catch (error) {
    console.error(`failed to record order ${orderId}: ${error.message}`);
    res.sendStatus(500);
  }
});

app.get('/login', (req, res) => {
  if (req.session && req.session.authenticated) {
    return res.redirect('/');
  }
  res.render('login', { ...branding, error: null });
});

app.post('/login', (req, res) => {
  const { username, password } = req.body;
  if (username === adminUser && password === adminPassword) {
    req.session.authenticated = true;
    req.session.username = username;
    return res.redirect('/');
  }
  res.status(401).render('login', { ...branding, error: 'Invalid username or password 🚫' });
});

app.post('/logout', (req, res) => {
  req.session.destroy(() => res.redirect('/login'));
});

// The order history. Supports searching by order id, item, or status.
app.get('/', requireAuth, async (req, res) => {
  const q = (req.query.q || '').trim();
  try {
    let result;
    if (q) {
      result = await pool.query(
        `SELECT * FROM orders
         WHERE order_id ILIKE $1 OR items::text ILIKE $1 OR status ILIKE $1
         ORDER BY updated_at DESC`,
        [`%${q}%`]
      );
    } else {
      result = await pool.query('SELECT * FROM orders ORDER BY updated_at DESC');
    }
    res.render('orders', { ...branding, orders: result.rows, q });
  } catch (error) {
    console.error(`failed to load orders: ${error.message}`);
    res.status(500).render('orders', { ...branding, orders: [], q, dbError: true });
  }
});

app.listen(port, () => {
  console.log(`admin portal ready to serve the order history on port ${port} 🧾`);
});

initDb();
