# Changelog

## 0.16.1

- **BBVA extracts from the phone app.** The app recognises the transactions that you already imported
  from the website, so they do not count twice. Import the first file of the phone app by hand.

## 0.16.0

- **Sensors.** Home Assistant can show your totals, such as the spending of the month and the budget left.
  Turn on **Sensors** in the options of the app. You need the Mosquitto app.
- **Weekly summary.** The guide has an automation that sends you the spending of the week on Telegram.

## 0.15.0

- **Tickets and their bank charge.** The app links a ticket to its charge when the amount, the date and
  the shop agree. If it is not sure, it asks you, and it remembers the name that the bank uses.
- **Pendiente del banco.** **Inicio** shows the tickets that the bank has not charged yet. They are not in
  your spending until the charge arrives, so nothing counts twice.
- **The products of a purchase.** A transaction shows the products of its ticket, and you can search for
  them in **Movimientos**.

## 0.14.0

- **Tickets from an automation.** Home Assistant sends the photo of a ticket, its data as JSON, or both.
  You do not need to open the app. The guide has an automation that you can copy.

## 0.13.0

- **Tickets.** **Más → Tickets** takes photos and PDFs of your purchases. Your own Ollama reads the shop,
  the date, the total and each product. Write its address in the options of the app.
- **Review.** The app checks that the products add up to the total. If something is wrong, the ticket
  waits for you with its photo next to the data.
- **Ollama can be off.** The tickets wait, and the app reads them when Ollama is back. A ticket does not
  change your totals.

## 0.12.0

- **Recurring charges.** **Más → Recurrentes** shows your subscriptions, bills and yearly payments, with
  what they cost per month and per year. If the app is wrong about a merchant, open a transaction and
  change **Se repite**.
- **Next charges and price rises.** You see the charges that the app expects in the next 60 days, and a
  warning when a price goes up.
- **What you bought.** Open a transaction and write its **Producto**. You see it below the shop, and you
  can search for it.
- **Only recurring.** **Movimientos** marks these charges and has a filter for them.

## 0.11.0

- **Import from an automation.** Home Assistant can send an extract to the app when it arrives at a
  webhook. The app finds the account and answers with the number of new and repeated transactions.
- **Nothing is guessed.** If the account is not clear or a row has an error, the file waits for you
  in **Importar**.

## 0.10.0

- **Change the name of a transaction.** The name can be for one transaction or for all
  with the same bank name, also the future ones. You always see the original text of the bank below.
- **Rules for names.** In **Reglas**, a rule can give a name, a category or both.
- **Change several names.** **Cambiar varios** also changes the name of the transactions that you mark.

## 0.9.0

- **A table of transactions.** On a computer, **Movimientos** is a table with the date, merchant,
  category, account and amount. On a phone it is a list, and money that comes in is green with a plus sign.
- **Filters always visible.** The dates, category and account are above the list. The list changes
  when you select one.
- **Clear totals.** Your income and spending are in large numbers, each one below its name.
- **The company of a direct debit.** When the bank writes only "Adeudo a su cargo", the app shows the
  company from the notes. This also corrects the transactions that you have, and your categories stay.
- **Help when nothing matches.** The page names the filters that you use. It can remove them or
  search in all the dates.

## 0.8.0

- **Dark design.** The app is always dark, with thin borders and one colour for each meaning: green
  is better and amber is a warning. The menu is at the bottom on every screen.
- **Your balance first.** **Inicio** starts with the total of your accounts. It names an account
  when its balance is missing.
- **The month in four figures.** See your spending, your income, the difference and the budget that
  is left. Each figure shows its change, and a line shows the last complete months.
- **Choose the months.** Buttons in **Inicio** show this month, the last 3, 6 or 12 months or a year.
  With **Elegir meses**, choose the first and the last month that you want to see.

## 0.7.0

- **Monthly budgets.** In **Más → Presupuestos**, write how much you want to spend in each category.
  The page shows your average of the last months to help you.
- **What is left.** **Inicio** shows how much is left in each budget, and warns you when you spend
  more. Select a budget to see its transactions.
- **Balance without writing it.** If the extract has no balance, the app adds up your transactions
  from the first one. If an earlier extract is missing, it asks you for the balance.
- **Cash counts as spending.** The cash that you withdraw is now in your spending, as **Efectivo
  sacado**. This also changes the figures of the earlier months.
- **Choose what counts.** A transfer now counts as spending when it goes out and as income when it
  comes in. Open a transaction and select **No contar** to leave it out of your totals.
- **Investments count.** Buying shares or funds is spending, in the new category **Inversiones**.
  Selling them is income.

## 0.6.0

- **Account balances.** **Inicio** shows the balance of each account and the total. Select an account
  to see a chart of the last year and the balance at the end of each month.
- **Accounts without a balance.** If the extract has no balance, write it once. The app calculates
  the other days.
- **Months from payday.** In **Más → Ajustes**, choose the day when your month starts.
- **Change several at once.** In **Movimientos**, select **Cambiar varios** to give one category to
  many transactions.

## 0.5.0

- **Home page of the month.** **Inicio** shows your spending, your income and the difference with the
  same days of the previous month. It also lists what you have to review.
- **Spending by category.** A bar shows how much goes to each category. Select a bar to see its
  transactions.
- **Longer periods.** See 3, 6 or 12 months or a complete year, with the spending of each month and
  the average.
- **Search.** In **Movimientos**, search a shop, a text of the bank or an amount.
- **Download.** Save the transactions that you see as a CSV file for a spreadsheet.

## 0.4.0

- **Categories.** Each transaction gets a category from the shop or the type of movement. Open a
  transaction to change it, for that one or for every transaction of the shop.
- **Clean shop names.** The branches of a chain have one name, and the changing numbers are gone. The
  text from the bank stays in the detail of the transaction.
- **Rules.** In **Más → Reglas**, give a category to every transaction that contains some words.
- **Transfers and cash.** Money moved between your accounts or withdrawn does not count as spending or
  income. The app suggests pairs that look like a transfer, and you decide.
- **Your own categories.** Add, rename or delete categories in **Más → Categorías**.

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
