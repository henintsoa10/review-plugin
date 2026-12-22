module.exports = {
  port: Number(process.env.PORT || 3000),
  databaseUrl: process.env.DATABASE_URL,
  pdfServiceUrl: process.env.PDF_SERVICE_URL,
  pdfServiceToken: process.env.PDF_SERVICE_TOKEN,
  largeInvoiceThreshold: Number(process.env.LARGE_INVOICE_THRESHOLD || 1000000),
};
