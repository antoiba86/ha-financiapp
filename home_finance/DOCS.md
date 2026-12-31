# Home Finance

Personal finances from bank extracts. Everything stays on your Home Assistant.

## Install

1. In Home Assistant, go to **Settings → Apps → App store**, open the menu and select **Repositories**.
2. Add `https://github.com/antoiba86/ha-financiapp`.
3. Open **Home Finance** and select **Install**. The first build takes a few minutes and needs internet access.
4. Start it and turn on **Show in sidebar**. It appears as **Finanzas** for administrators.

## Update

1. Select **Check for updates** in the App store menu, then update the app.
2. Compare the build id at the bottom of any page with the expected one. If it differs, Home Assistant is still running old files.

To print the expected build id, run this in the `home_finance` folder:

```shell
python3 -m app.version
```

## Import an extract

1. Add your account in **Más → Cuentas**.
2. Download the extract from your bank as Excel or CSV.
3. Open **Importar**, select the account and the file, then select **Revisar**. The app reads the file in the background, so you can leave the page. The file waits for you in **Pendientes**.
4. Check the page. If the dates or amounts look wrong, select **Cambia las columnas**.
5. Select **Importar**.

The app marks a row as repeated when the account already has it. If the row is a different transaction, open **Ya importados** and select it before you import.

To undo an import, open it in **Importar** and select **Deshacer esta importación**.

## See your month

**Inicio** starts with the total of your accounts. If the balance of an account is missing, the page names it and the total does not include it.

Below the total, four figures show the current month, or the last month with transactions. Use the arrows to change the month, or the buttons for several months or a year. To see other months, open **Elegir meses**, select the first and the last month, then select **Ver**.

The line in a figure shows up to 6 complete months. The current month is not in the line, because it is not complete.

In the current month, the app compares the days until your last imported transaction with the same days of the previous month.

### Start the month on payday

1. Go to **Más → Ajustes**.
2. Select the first day when your salary can arrive, then select **Guardar**.

With day 27, February goes from 27 January to 26 February. This changes every month in the app. To go back, select day 1.

## Set a budget

1. Go to **Más → Presupuestos**.
2. Write how much you want to spend each month in a category. Leave a category empty if you do not want a budget for it.
3. Select **Guardar**.

Below each category, the page shows your average of the last 3 complete months. It is too low if an extract of those months is missing.

**Inicio** shows the most used budget first. The total is only for the categories with a budget. Because a refund makes the spending smaller, it also gives money back to the budget.

The budget is the same for every month. If you change it, the earlier months use the new amount too.

## See your balances

**Inicio** shows the balance of each account. Select an account to see its chart and the balance at the end of each month. Touch the chart to see the balance of a day.

Some banks, such as Trade Republic, do not give the balance in the extract. The app then adds up all the transactions of the account, starting from zero. This is correct when you import every transaction since you opened the account.

If the balance is different from the one in your bank, or if the app cannot calculate it, an earlier extract is missing. Import that extract, or open the account, write the balance and the day, then select **Guardar**. The app calculates the other days from your transactions.

## See your transactions

1. Open **Movimientos**, or select an account in **Inicio** and then **Ver movimientos**.
2. To search, write a shop, a text of the bank or an amount such as `45,30`, then select **Buscar**.
3. To filter, select the dates, a category or an account. To see everything again, select **Quitar los filtros**.
4. To save the list, select **Descargar en CSV**.

The totals are for what you select. A transfer counts as spending when it goes out and as income when it comes in. Withdrawn cash counts as spending when you withdraw it. A refund makes the spending smaller.

### Choose what counts

Open a transaction and select **No contar** to leave it out of your spending and income. To count it again, open it and select **Contar como gasto** or **Contar como ingreso**. To do this for every transaction with the same name, change the category to **No cuenta** and leave **Usarla siempre** selected.

Buying shares or funds counts as spending in **Inversiones**, and selling them counts as income.

## Categories and rules

To change a category, open the transaction, select the category and select **Guardar**. To use it for every transaction of that shop, leave **Usarla siempre** selected. This adds a rule.

To change a name, open the transaction, write the name and select **Guardar el nombre**. To use it for every transaction with that bank name, also the future ones, leave **Usarlo siempre** selected, which adds a rule. You can always see the original text of the bank below.

If the bank does not name the company or the person, the new name is only for that transaction. For the future ones, add a rule with some words of the bank text.

To change several transactions, select **Cambiar varios** below the list in **Movimientos**. Mark the transactions, then select a category, write a name or do both. This does not add a rule.

To add a rule for some words of the bank text, go to **Más → Reglas**. A rule can give a name, a category or both. The newest rule wins. A rule never changes what you changed by hand.

When the same amount leaves one account and enters another within 5 days, **Movimientos** shows a possible transfer. Until you answer, it counts as spending in one account and as income in the other. If both accounts are yours, answer **Sí** to leave the pair out of your totals.

## Data and backups

Everything is stored in the app's `/data` folder and included in Home Assistant backups. The app stops briefly while a backup is made. Uninstalling the app can delete its data, so make a backup first.
