# Agent Search on the deployed Agent Engine agent: a 3-question check (6 Dec 2026)

Resource: `projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752`, after the 6 Dec morning redeploy (`ASKFIRST_RETRIEVAL=hybrid`).

**How to read it.** `search_policy` scores near 0.033 are reciprocal-rank fusion scores (the hybrid), not BM25 scores. Because the hybrid falls back to BM25 when Agent Search fails or finds nothing, the agent's own logs decide which index answered: in the 40 minutes around these queries there was no error from Agent Search, and exactly one line `agent search returned nothing for 'Zentrix Fasteners buy fasteners'; using BM25` (agent_search.py:73), for question 2. So questions 1 and 3 were answered by Agent Search fused with BM25, and question 2 by BM25 alone (the vendor's name appears in no clause, only in the vendor list).

---

# Query to the deployed AskFirst agent on Agent Engine

- Resource: `projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752`
- Asked: 2026-12-06 02:35 India Standard Time
- Question: Can I email our product cost sheet to a client in Germany? They have signed an NDA.
- Time to full answer: 10.2 s

Typed text never commits: the confirm link opens the AskFirst page, where the user presses Confirm (same gate).

- tool call `get_employee` {"employee_id": "E101"}
- tool result `get_employee`: {"employee": {"id": "E101", "name": "Shashikant Dev", "title": "Maintenance Manager", "location": "Pune plant", "role": "manager", "manager_id": "E201", "approval_limit_inr": 200000, "exception_ceiling_inr": 250000, "exceptions_used_this_quarter": 1, "exceptions_left_this_quarter": 1, "reporting_line": [{"id": "E201", "name": "Ravi Menon", "title": "Director, Operations Pune", "role": "director", 
- tool call `search_policy` {"query": "product cost sheet email client NDA Germany confidentiality sharing"}
- tool result `search_policy`: {"clauses": [{"clause_id": "DSH-2.2", "policy": "Data Sharing Policy", "version": "2.0", "section": "2. Sharing with clients and partners", "text": "Confidential data may be shared with a client or partner only if there is a signed NDA, the employee's manager approves, and the file is sent through the Larkspur Share portal. Email attachments are not allowed for Confidential data.", "score": 0.033}
**askfirst**: According to Larkspur policy:

* Under clause **DSH-1.3**, product cost sheets are classified as **Confidential data**.
* Under clause **DSH-2.2**, you **cannot** send Confidential data as an email attachment. It must be shared via the Larkspur Share portal. Additionally, doing so requires your manager's approval.

Since the client has already signed an NDA, would you like me to prepare an approval request to your manager, Ravi Menon, to share this document through the Larkspur Share portal?

---

# Query to the deployed AskFirst agent on Agent Engine

- Resource: `projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752`
- Asked: 2026-12-06 02:35 India Standard Time
- Question: Can I buy fasteners from Zentrix Fasteners?
- Time to full answer: 7.7 s

Typed text never commits: the confirm link opens the AskFirst page, where the user presses Confirm (same gate).

- tool call `get_employee` {"employee_id": "E101"}
- tool result `get_employee`: {"employee": {"id": "E101", "name": "Shashikant Dev", "title": "Maintenance Manager", "location": "Pune plant", "role": "manager", "manager_id": "E201", "approval_limit_inr": 200000, "exception_ceiling_inr": 250000, "exceptions_used_this_quarter": 1, "exceptions_left_this_quarter": 1, "reporting_line": [{"id": "E201", "name": "Ravi Menon", "title": "Director, Operations Pune", "role": "director", 
- tool call `search_policy` {"query": "Zentrix Fasteners buy fasteners"}
- tool result `search_policy`: {"clauses": [{"clause_id": "PRC-3.5", "policy": "Procurement and Spend Policy", "version": "3.2", "section": "3. Vendors", "text": "An employee may not approve a purchase from a vendor in which they or a relative has an interest. The purchase goes to the employee's manager instead.", "score": 0.033}, {"clause_id": "PRC-5.2", "policy": "Procurement and Spend Policy", "version": "3.2", "section": "5
**askfirst**: What is the amount of the purchase?

---

# Query to the deployed AskFirst agent on Agent Engine

- Resource: `projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752`
- Asked: 2026-12-06 02:36 India Standard Time
- Question: What is the most I can approve on my own for a single purchase?
- Time to full answer: 17.7 s

Typed text never commits: the confirm link opens the AskFirst page, where the user presses Confirm (same gate).

- tool call `get_employee` {"employee_id": "E101"}
- tool result `get_employee`: {"employee": {"id": "E101", "name": "Shashikant Dev", "title": "Maintenance Manager", "location": "Pune plant", "role": "manager", "manager_id": "E201", "approval_limit_inr": 200000, "exception_ceiling_inr": 250000, "exceptions_used_this_quarter": 1, "exceptions_left_this_quarter": 1, "reporting_line": [{"id": "E201", "name": "Ravi Menon", "title": "Director, Operations Pune", "role": "director", 
- tool call `search_policy` {"query": "approval limit single purchase delegation of authority"}
- tool result `search_policy`: {"clauses": [{"clause_id": "PRC-2.5", "policy": "Procurement and Spend Policy", "version": "3.2", "section": "2. Approval limits by role", "text": "Limits apply per purchase. Splitting one purchase into smaller orders to stay under a limit is prohibited and is a reportable breach under PRC-7.1.", "score": 0.033}, {"clause_id": "PRC-2.1", "policy": "Procurement and Spend Policy", "version": "3.2", 
- tool call `search_policy` {"query": "manager approval limit"}
- tool result `search_policy`: {"clauses": [{"clause_id": "PRC-2.2", "policy": "Procurement and Spend Policy", "version": "3.2", "section": "2. Approval limits by role", "text": "A manager may approve a purchase of up to INR 2,00,000 (two lakh).", "score": 0.033}, {"clause_id": "PRC-2.6", "policy": "Procurement and Spend Policy", "version": "3.2", "section": "2. Approval limits by role", "text": "Nobody may approve a purchase t
**askfirst**: Under clause **PRC-2.2**, as a manager, you can approve a single purchase of up to **two lakh** (INR 2,00,000) on your own. 

However, under clause **PRC-4.1**, for an urgent operational need, you can use a spend exception to approve a purchase up to your exception ceiling of **two and a half lakh** (INR 2,50,000).

