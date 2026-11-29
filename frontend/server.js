const express = require('express');
const path = require('path');

const app = express();
const distPath = path.join(__dirname, 'dist', 'frontend', 'browser');

app.get('/config.js', function (req, res) {
  const config = {
    backendPublicDomain: process.env.BACKEND_PUBLIC_DOMAIN || '',
  };
  const serializedConfig = JSON.stringify(config).replace(/</g, '\\u003c');

  res.set('Cache-Control', 'no-store');
  res.type('application/javascript').send(`window.__APP_CONFIG__ = ${serializedConfig};`);
});

// This server does not host the API. Without this, a missing
// BACKEND_PUBLIC_DOMAIN would return index.html for API requests.
app.use('/api', function (req, res) {
  res.status(503).json({
    detail: 'Backend URL is not configured. Set BACKEND_PUBLIC_DOMAIN in the frontend deployment.',
  });
});

app.use(express.static(distPath));
app.get(/.*/, function (req, res) {
  res.sendFile(path.join(distPath, 'index.html'));
});

app.listen(process.env.PORT || 4200);
