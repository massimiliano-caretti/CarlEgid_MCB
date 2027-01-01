# crm

Mini CRM: `Client` records loaded from CSV, invoices (`crm.billing`) and reports (`crm.reports`).

    from crm import Client, load_clients
    clients = load_clients("clients.csv")
