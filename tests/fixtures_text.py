"""Synthetic exchange pages and anchor letter for a fictional issuer ("Demo Optics Limited").

The layouts follow the public NSE and anchor-letter formats (labels wrapped across lines, a page break in
the middle of a sentence, browser print headers), but every name and number is invented and consistent:

issue 60,00,000 shares = fresh 20,00,000 + OFS 40,00,000; employee 20,000; net offer 59,80,000;
QIB 50% = 29,90,000 (anchor 17,94,000 + net 11,96,000); NIB 15% = 8,97,000 (5,98,000 + 2,99,000);
retail 35% = 20,93,000; lot 36; max QIB bid = floor((60,00,000 - 20,000 - 17,94,000) / 36) x 36 = 41,85,972.
"""

PRINT_FOOTER = "https://www.nseindia.com/market-data/issue-information?symbol=DEMOOPT&series=EQ&type=Active {n}/3"

NSE_ISSUE_PAGES = [
    """Market Watch
Active
Demo Optics
Limited
Symbol DEMOOPT
Issue Period 02-Nov-2026 to 04-Nov-2026
Issue Size
"Initial Public Offer comprising of Fresh Issue of up to 20,00,000 Equity Shares and Offer for Sale of up to
40,00,000 Equity Shares (including Employee Reservation Portion of up to 20,000 Equity Shares and Anchor
Home  Market Watch  Issue Information
DEMOOPT
CAS Option Chain Market Turnover Listings IPO Circulars Daily Report Holidays
02 Nov 2026 | 11:05 (IST)
11/2/26, 11:07 AM Issue Information - NSE India
"""
    + PRINT_FOOTER.format(n=1),
    """reservation portion of 17,94,000 Equity Shares)"
Issue Type 100% Book Building
Price Range Rs. 390 to Rs. 410 per Equity Share
Discount Rs. 20 per equity share to Eligible Employees
Face Value Rs. 10 per Equity Share
Tick Size Re. 1
Bid Lot 36 Equity Shares and in multiples thereof
Minimum Order
Quantity
36 Equity Shares
Maximum
Subscription
Amount for Retail
Investor
"Rs. 2,00,000"
Maximum
Subscription
Amount for Eligible
Employee
"Rs. 5,00,000"
Maximum Bid
Quantity for QIB
Investors
"41,85,972 Equity Shares in multiple of 36 Equity Shares"
Maximum Bid
Quantity for NIB
Investors
"29,89,980 Equity Shares in multiple of 36 Equity Shares"
Book Running Lead
Managers
Demo Capital Limited and Sample Securities Limited
Sponsor Bank Example Bank Limited
Categories "FI, IC, MF, FII, OTH, CO, IND, NOH and EMP"
CAS Option Chain Market Turnover Listings IPO Circulars Daily Report Holidays
11/2/26, 11:07 AM Issue Information - NSE India
"""
    + PRINT_FOOTER.format(n=2),
    """Name of the
Registrar
Demo Registry Services Limited
Address of the
Registrar
"12, Example Road, Mumbai 400 001, Maharashtra, India"
CAS Option Chain Market Turnover Listings IPO Circulars Daily Report Holidays
11/2/26, 11:07 AM Issue Information - NSE India
"""
    + PRINT_FOOTER.format(n=3),
]

NSE_PARAMS_PAGES = [
    """National Stock Exchange of India Limited
Security Parameters – Demo Optics Limited - EQ (Mainboard) IPO
Security symbol DEMOOPT
Series EQ
Issue size Initial Public Offer comprising of Fresh Issue of up to 20,00,000 Equity Shares and Offer for Sale of up to 40,00,000
Equity Shares (including Employee Reservation Portion of up to 20,000 Equity Shares and Anchor reservation portion of
17,94,000 Equity Shares)
Face Value Rs. 10 per Equity Share
Price Range Rs. 390 to Rs. 410 per Equity Share
Discount Rs. 20 per Equity Share offered to Eligible Employees
Lot size 36 Equity shares and in multiples thereof
Minimum Order Size 36 Equity Shares
Tick size Re.1
Book Running Lead Managers Demo Capital Limited and Sample Securities Limited
Sponsor Bank Example Bank Limited
Registrar to Issue Demo Registry Services Limited
Issue Period 02-Nov-2026 to 04-Nov-2026
QIB and NIB Closure Date & Time 04-Nov-2026 (upto 4:00 P.M.)
""",
    """No. Main Category
1 QIB
Not more than
11,96,000
Equity Shares
(Excluding
Anchor portion
of 17,94,000
Equity Shares)
Such number of Equity Shares in multiples of 36
No
2
NIB
(Total)
Not less than
8,97,000
Equity Shares
No 2(A) NIB (Above 10 Lakhs)
5,98,000
Equity Shares
2(B)
NIB (between
200001 to
1000000
Lakhs)
2,99,000
Equity Shares
3 Retail
Not less than
20,93,000
Equity Shares
4 Eligible Employee Up to 20,000 Equity Shares
Total Issue Size (1+2+3+4) 42,06,000 Equity Shares
The category sizes are calculated at the Higher end of the Price Band of Rs. 410
""",
    """Maximum bid quantity and value
QIB 41,85,972 Equity shares Rs. 1,71,62,48,520
NIB 29,89,980 Equity shares Rs. 1,22,58,91,800
QIBs and NIBs shall neither withdraw nor lower the size of their bids at any stage
""",
]

ANCHOR_PAGES = [
    """CIN: U00000MH2001PLC000000 www.example.com
 Demo Optics Limited
Date: November 3, 2026
Listing Department
National Stock Exchange of India Limited
Re: Initial public offering of equity shares of face value of ₹ 10 each of Demo Optics Limited (the “Offer”).
Dear Sir/ Madam,
The Board of Directors of our Company at their meeting held on November 3, 2026, in consultation with Demo Capital
Limited (the “BRLM”), has finalized the allocation of 4,00,000 Equity Shares in aggregate, to Anchor Investors at the
Anchor Investor Allocation Price of ₹410.00/- per Equity Share (including share premium of ₹ 400.00/- per Equity
Share) in the following manner:
S.
No.
Name of the Anchor Investor No. of Equity Shares allocated
1. DEMO MUTUAL FUND - DEMO FLEXI CAP FUND 1,20,000 30.00% 410.00 4,92,00,000.00
2. DEMO MUTUAL FUND - DEMO SMALL CAP
FUND 80,000 20.00% 410.00 3,28,00,000.00
3.
SAMPLE MUTUAL FUND - SAMPLE FOCUSED FUND 60,000 15.00% 410.00 2,46,00,000.00
4. DEMO LIFE INSURANCE COMPANY LIMITED 90,000 22.50% 410.00 3,69,00,000.00
5. EXAMPLE OFFSHORE FUND PCC 50,000 12.50% 410.00 2,05,00,000.00
TOTAL 4,00,000 100.00% 16,40,00,000.00
""",
    """Out of the total allocation of 4,00,000 Equity Shares to the Anchor Investors, 2,60,000 Equity Shares (i.e. 65.00% of
the total allocation to Anchor Investors) were allocated to 2 domestic Mutual Funds applied through a total of 3 schemes.
Set forth below is a scheme-wise detail of mutual funds:
1. DEMO MUTUAL FUND - DEMO FLEXI CAP FUND 1,20,000 30.00% 410.00 4,92,00,000.00
2. DEMO MUTUAL FUND - DEMO SMALL CAP FUND 80,000 20.00% 410.00 3,28,00,000.00
3. SAMPLE MUTUAL FUND - SAMPLE FOCUSED FUND 60,000 15.00% 410.00 2,46,00,000.00
TOTAL 2,60,000 65.00% 10,66,00,000.00
Out of the total allocation of 4,00,000 Equity Shares to the Anchor Investors, 90,000 Equity Shares (i.e. 22.50% of the
total allocation to Anchor Investors) were allocated to 1 Life Insurance Company (through 1 schemes).
1. DEMO LIFE INSURANCE COMPANY LIMITED 90,000 22.50% 410.00 3,69,00,000.00
TOTAL 90,000 22.50% 3,69,00,000.00
The allocation is in accordance with the Red Herring Prospectus dated October 28, 2026 and the price band
advertisement dated October 28, 2026 and published on October 29, 2026.
""",
]
