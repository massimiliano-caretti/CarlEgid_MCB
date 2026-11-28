# crm

Mini CRM: `Customer` records loaded from CSV, invoices (`crm.billing`) and reports (`crm.reports`).

    from crm import Customer, load_customers
    customers = load_customers("customers.csv")
