# Changelog

## 0.3.2

- **Transactions by account and month.** Select an account and a month in **Movimientos** to see
  their transactions, with the money in and out. You can now go back through the complete history.
- **Accounts on the home page.** Select an account in **Inicio** to see its transactions.

## 0.3.1

- **Files are read in the background.** The page shows the percentage and the row that the app
  reads, and opens the preview when it is ready. You can leave the page and find the file in
  **Importar**.

## 0.3.0

- **Import extracts.** Upload a file from your bank and check the new, repeated and wrong rows. The
  app saves nothing until you confirm.
- **No repeated transactions.** You can import overlapping extracts of the same account. Equal
  purchases on the same day all stay.
- **Undo.** You can remove a complete import. The app warns you when a later import depends on it.
- **Column choice.** If the app does not recognise a file, you say what each column contains. It
  remembers the answer for the next file.
- **Transactions.** The **Movimientos** page lists the 200 latest transactions.

## 0.2.1

- **Base image update.** The app uses the Home Assistant base image of December 2026.

## 0.2.0

- **Bank file check.** The diagnostics page says how many transactions it can read in a BBVA or Trade
  Republic extract, and which rows have errors. Nothing is saved yet.

## 0.1.0

- App skeleton with ingress, database and phone-first layout.
- Add and delete accounts.
- Diagnostics page to test uploads and downloads.
