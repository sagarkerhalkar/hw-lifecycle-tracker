"""Owner's numbers: sales, money collected, service turnaround, warranty cost, vendors, technicians, faulty models."""
from ..db import all_, one


def summary(start, end):
    """All figures for invoices / tickets dated start..end (YYYY-MM-DD, inclusive)."""
    e = end + " 23:59:59"
    s = {}
    s["sales"] = one("SELECT count(*) n, COALESCE(SUM(subtotal),0) net, COALESCE(SUM(tax),0) tax, COALESCE(SUM(total),0) total"
                     " FROM invoices WHERE status != 'cancelled' AND kind = 'sale' AND invoice_date BETWEEN ? AND ?", (start, end))
    s["service"] = one("SELECT count(*) n, COALESCE(SUM(total),0) total FROM invoices WHERE status != 'cancelled'"
                       " AND kind = 'service' AND invoice_date BETWEEN ? AND ?", (start, end))
    s["contracts"] = one("SELECT count(*) n, COALESCE(SUM(total),0) total FROM invoices WHERE status != 'cancelled'"
                         " AND kind = 'contract' AND invoice_date BETWEEN ? AND ?", (start, end))
    s["collected"] = one("SELECT count(*) n, COALESCE(SUM(amount),0) total FROM payments WHERE paid_on BETWEEN ? AND ?",
                         (start, end))
    s["by_method"] = all_("SELECT method, count(*) n, SUM(amount) total FROM payments WHERE paid_on BETWEEN ? AND ?"
                          " GROUP BY method ORDER BY total DESC", (start, end))
    s["due_total"] = one("SELECT COALESCE(SUM(i.total - COALESCE((SELECT SUM(amount) FROM payments p WHERE p.invoice_id = i.id),0)),0) d"
                         " FROM invoices i WHERE i.status != 'cancelled'")["d"]
    s["tickets_opened"] = one("SELECT count(*) n FROM tickets WHERE created_at BETWEEN ? AND ?", (start, e))["n"]
    s["tickets_closed"] = one("SELECT count(*) n FROM tickets WHERE closed_at BETWEEN ? AND ?", (start, e))["n"]
    s["tat"] = one("SELECT count(*) n, AVG(julianday(closed_at) - julianday(created_at)) avg_days,"
                   " MAX(julianday(closed_at) - julianday(created_at)) max_days FROM tickets"
                   " WHERE closed_at BETWEEN ? AND ?", (start, e))
    s["by_channel"] = all_("SELECT channel, count(*) n FROM tickets WHERE created_at BETWEEN ? AND ? GROUP BY channel"
                           " ORDER BY n DESC", (start, e))
    s["by_cover"] = all_("SELECT coverage, count(*) n FROM tickets WHERE created_at BETWEEN ? AND ? GROUP BY coverage"
                         " ORDER BY n DESC", (start, e))
    s["warranty_cost"] = all_("SELECT r.number, r.cover_case, a.serial, v.name vendor FROM vendor_rmas r"
                              " JOIN assets a ON a.id = r.asset_id JOIN vendors v ON v.id = r.vendor_id"
                              " WHERE r.cover_case = 'customer_only' AND r.created_at BETWEEN ? AND ?", (start, e))
    s["vendors"] = all_("SELECT v.name, count(r.id) n,"
                        " SUM(CASE WHEN r.status = 'rejected' OR r.outcome = 'rejected' THEN 1 ELSE 0 END) rejected,"
                        " AVG(CASE WHEN r.outcome_at IS NOT NULL AND r.dispatched_at IS NOT NULL"
                        " THEN julianday(r.outcome_at) - julianday(r.dispatched_at) END) tat"
                        " FROM vendors v JOIN vendor_rmas r ON r.vendor_id = v.id WHERE r.created_at BETWEEN ? AND ?"
                        " GROUP BY v.id ORDER BY n DESC", (start, e))
    s["technicians"] = all_("SELECT username, count(DISTINCT ticket_id) tickets, SUM(minutes) minutes FROM ticket_time"
                            " WHERE started_at BETWEEN ? AND ? GROUP BY username ORDER BY minutes DESC", (start, e))
    s["closed_by_tech"] = all_("SELECT COALESCE(assigned_to, '(unassigned)') who, count(*) n FROM tickets"
                               " WHERE closed_at BETWEEN ? AND ? GROUP BY who ORDER BY n DESC", (start, e))
    s["faulty_models"] = all_("SELECT p.brand, p.model, p.category, count(*) n FROM tickets t JOIN assets a ON a.id = t.asset_id"
                              " JOIN products p ON p.id = a.product_id WHERE t.created_at BETWEEN ? AND ?"
                              " GROUP BY p.id ORDER BY n DESC LIMIT 10", (start, e))
    s["top_customers"] = all_("SELECT c.name, count(*) n, SUM(i.total) total FROM invoices i JOIN customers c ON c.id = i.customer_id"
                              " WHERE i.status != 'cancelled' AND i.invoice_date BETWEEN ? AND ? GROUP BY c.id"
                              " ORDER BY total DESC LIMIT 10", (start, end))
    from . import costing

    s["repair_costing"] = costing.totals(start, end)
    s["ratings"] = one("SELECT count(*) n, AVG(CAST(substr(note, 18, 1) AS INTEGER)) avg FROM ticket_events"
                       " WHERE note LIKE 'Customer rating: _/5' AND created_at BETWEEN ? AND ?", (start, e))
    return s


EXPORTS = {
    "invoices": ("SELECT i.number, i.invoice_date, i.kind, c.name customer, i.subtotal, i.tax, i.total, i.status,"
                 " COALESCE((SELECT SUM(amount) FROM payments p WHERE p.invoice_id = i.id), 0) paid"
                 " FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.invoice_date BETWEEN ? AND ?"
                 " ORDER BY i.invoice_date", "date"),
    "payments": ("SELECT p.paid_on, i.number invoice, c.name customer, p.amount, p.method, p.reference, p.actor"
                 " FROM payments p JOIN invoices i ON i.id = p.invoice_id JOIN customers c ON c.id = p.customer_id"
                 " WHERE p.paid_on BETWEEN ? AND ? ORDER BY p.paid_on", "date"),
    "tickets": ("SELECT t.number, t.created_at, t.closed_at, c.name customer, a.serial, t.subject, t.status, t.coverage,"
                " t.channel, t.assigned_to, t.quote_amount FROM tickets t LEFT JOIN customers c ON c.id = t.customer_id"
                " LEFT JOIN assets a ON a.id = t.asset_id WHERE t.created_at BETWEEN ? AND ? ORDER BY t.id", "ts"),
    "vendor_rmas": ("SELECT r.number, r.created_at, v.name vendor, r.vendor_rma_no, a.serial, r.route, r.mode, r.status,"
                    " r.outcome, r.cover_case, r.dispatched_at, r.outcome_at, r.closed_at FROM vendor_rmas r"
                    " JOIN vendors v ON v.id = r.vendor_id JOIN assets a ON a.id = r.asset_id"
                    " WHERE r.created_at BETWEEN ? AND ? ORDER BY r.id", "ts"),
    "time": ("SELECT t.number ticket, w.username, w.started_at, w.ended_at, w.minutes, w.note FROM ticket_time w"
             " JOIN tickets t ON t.id = w.ticket_id WHERE w.started_at BETWEEN ? AND ? ORDER BY w.id", "ts"),
}


def export_rows(name, start, end):
    sql, kind = EXPORTS[name]
    return all_(sql, (start, end + " 23:59:59" if kind == "ts" else end))
