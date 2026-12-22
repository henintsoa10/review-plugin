const express = require('express');
const invoices = require('./routes/invoices');
const reports = require('./routes/reports');
const lines = require('./routes/lines');

const app = express();
app.use(express.json());
app.use('/invoices', invoices);
app.use('/invoices', lines);
app.use('/reports', reports);
app.use((err, req, res, next) => {
  console.error(err);
  res.status(500).json({ error: 'internal_error' });
});

module.exports = app;
