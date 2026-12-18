"""A synthetic red herring prospectus for the fictional "Demo Optics Limited" (every value invented).

It matches the synthetic NSE fixtures (2,000,000 fresh shares, 4,000,000 offered for sale, 20,000 for employees,
face value Rs 10) and is internally consistent, so tests can check arithmetic as well as reading:

* shares: 18,000,000 before the offer + 2,000,000 fresh = 20,000,000 after;
* promoters 5,400,000 + 3,600,000 and promoter group 900,000 = 9,900,000 = row (A), 55.00%;
* selling shareholders 1,000,000 + 500,000 + 300,000 + 1,500,000 + 700,000 = 4,000,000 = the offer for sale;
* every peer P/E equals its closing price divided by diluted EPS, and the industry average is their mean;
* EPS and NAV follow from profit, net worth and the share count; the CIN carries the incorporation year (2012).

The board table prints addresses and dates of birth on purpose: tests check they never reach a record.
"""

from __future__ import annotations

COVER = """\
RED HERRING PROSPECTUS
Dated October 20, 2026
Please read Section 32 of the Companies Act, 2013
100% Book Built Offer
DEMO OPTICS LIMITED
CORPORATE IDENTITY NUMBER: U33100MH2012PLC123456
REGISTERED OFFICE CONTACT PERSON EMAIL AND TELEPHONE WEBSITE
Plot 7, Sample Industrial Estate, Pune 411 001, Maharashtra, India
OUR PROMOTERS: MEERA KALVANI AND ROHAN TESKAR
DETAILS OF THE OFFER TO PUBLIC
TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY
Fresh Issue and Offer for Sale Up to 2,000,000 Equity Shares of face value of ₹10 each aggregating up to ₹[●] million
The Offer is being made pursuant to Regulation 6(1) of the Securities and Exchange Board of India (Issue of Capital and
Disclosure Requirements) Regulations, 2018, as amended ("SEBI ICDR Regulations").
DETAILS OF THE SELLING SHAREHOLDERS, OFFER FOR SALE AND WEIGHTED AVERAGE COST OF ACQUISITION
NAME TYPE NUMBER OF EQUITY SHARES OFFERED/ AMOUNT WEIGHTED AVERAGE COST OF ACQUISITION PER EQUITY SHARE (₹)
Meera Kalvani Promoter Selling Shareholder Up to 1,000,000 Equity Shares of face value of ₹10 each aggregating to ₹[●] million Nil
Rohan Teskar Promoter Selling Shareholder Up to 500,000 Equity Shares of face value of ₹10 each aggregating to ₹[●] million 12.50
Kalvani Family Trust Promoter Group Selling Shareholder Up to 300,000 Equity Shares of face value of ₹10 each aggregating to ₹[●] million 25.00
Sample Ventures Fund I Investor Selling Shareholder Up to 1,500,000 Equity Shares of face value of ₹10 each aggregating to ₹[●] million 88.40
Example Capital LLP Investor Selling Shareholder Up to 700,000 Equity Shares of face value of ₹10 each aggregating to ₹[●] million 140.00
For the complete list of the Selling Shareholders, see "Other Regulatory and Statutory Disclosures" on page 13.
"""

COVER_2 = """\
RISKS IN RELATION TO THE FIRST OFFER
This being the first public offering of Equity Shares of our Company, there has been no formal market for the Equity
Shares. The face value of the Equity Shares is ₹10 each.
LISTING
The Equity Shares offered through this Red Herring Prospectus are proposed to be listed on the Stock Exchanges, being BSE
Limited ("BSE") and National Stock Exchange of India Limited ("NSE"). Our Company has received in-principle approvals from
BSE and NSE for the listing of the Equity Shares pursuant to their letters each dated September 25, 2026. For the purposes
of the Offer, NSE is the Designated Stock Exchange.
BOOK RUNNING LEAD MANAGERS
DEMO CAPITAL LIMITED
SAMPLE SECURITIES LIMITED
REGISTRAR TO THE OFFER
DEMO REGISTRY SERVICES LIMITED
"""

CONTENTS = """\
TABLE OF CONTENTS
SECTION II - RISK FACTORS
RISK FACTORS ..................................................... 1
SECTION III - INTRODUCTION
THE OFFER ........................................................ 2
SUMMARY FINANCIAL INFORMATION .................................... 3
GENERAL INFORMATION .............................................. 4
CAPITAL STRUCTURE ................................................ 5
OBJECTS OF THE OFFER ............................................. 6
BASIS FOR OFFER PRICE ............................................ 7
SECTION IV - ABOUT OUR COMPANY
INDUSTRY OVERVIEW ................................................ 15
OUR BUSINESS ..................................................... 16
HISTORY AND CERTAIN CORPORATE MATTERS ............................ 9
OUR MANAGEMENT ................................................... 10
OUR PROMOTERS AND PROMOTER GROUP ................................. 11
SECTION VI - LEGAL AND OTHER INFORMATION
OUTSTANDING LITIGATION AND MATERIAL
DEVELOPMENTS ..................................................... 12
OTHER REGULATORY AND STATUTORY DISCLOSURES ....................... 13
SECTION VII - OFFER INFORMATION
OFFER STRUCTURE .................................................. 14
"""

RISK_FACTORS = """\
1
SECTION II - RISK FACTORS
RISK FACTORS
An investment in equity shares involves a high degree of risk. Investors should consider all the information in this Red
Herring Prospectus, including the risks described below, before making an investment in our Equity Shares.
Internal Risk Factors
1. We depend on a few customers in the defence and industrial segments for a large share of our revenue, and the loss
of any of them could reduce our revenue and profitability.
Our five largest customers contributed 61.20% of our revenue from operations in Fiscal 2026. A fall in orders from any
of them could affect our business, results of operations and financial condition.
2. All our manufacturing takes place at one facility in Pune, and any disruption there could affect our operations.
Our lens-grinding, coating and assembly lines are located at a single site. A fire, a flood or a long power failure
there could halt production for an extended period.
3. We import a part of our optical glass, and changes in its price, in duties or in supply could increase our costs.
In Fiscal 2026, imported raw materials made up 38.50% of our total purchases of raw materials.
12. There are outstanding legal proceedings involving our Company and our Promoters.
The summary of such outstanding material legal and regulatory proceedings as on the date of this Red Herring Prospectus
is set out below:
Category of individuals/ entities Criminal proceedings Tax proceedings Statutory or regulatory actions Disciplinary actions
by the SEBI or Stock Exchanges against our Promoters in the last five years Material civil litigations as per the
Materiality Policy Aggregate amount involved* (in ₹ million)
Company
Against our Company Nil 2 Nil N.A. 1
# 12.40
By our Company 1 N.A. N.A. N.A. Nil 3.10
Directors (other than our Promoters)
Against our Directors Nil Nil Nil N.A. Nil Nil
By our Directors Nil Nil N.A. N.A. Nil Nil
Promoters
Against our Promoters Nil 1 Nil Nil Nil 0.85
By our Promoters Nil Nil N.A. N.A. Nil Nil
* To the extent quantifiable.
# Includes a claim by a former distributor for unpaid commission.
"""

THE_OFFER = """\
2
SECTION III - INTRODUCTION
THE OFFER
The following table summarises details of the Offer:
Offer(1) Up to 6,000,000 Equity Shares of face value of ₹10 each, aggregating to ₹[●] million
of which:
Fresh Issue(1) Up to 2,000,000 Equity Shares of face value of ₹10 each, aggregating to ₹[●] million
Offer for Sale(2) Up to 4,000,000 Equity Shares of face value of ₹10 each, aggregating to ₹[●] million
which includes:
Employee Reservation Portion(3) Up to 20,000 Equity Shares of face value of ₹10 each, aggregating to ₹[●] million
Net Offer Up to 5,980,000 Equity Shares of face value of ₹10 each
Pre-Offer and Post-Offer Equity Shares
Equity Shares outstanding prior to the Offer 18,000,000 Equity Shares of face value of ₹10 each
Equity Shares outstanding after the Offer 20,000,000 Equity Shares of face value of ₹10 each
Use of proceeds of the Offer: Our Company will not receive any proceeds from the Offer for Sale. For the use of the Net
Proceeds of the Fresh Issue, see "Objects of the Offer" on page 6.
"""

# Every identity holds: total assets = total equity + total liabilities; the three cash flows add up to the change in
# cash; opening + change = closing, which is the balance sheet's cash. EBITDA (PBT + finance costs + depreciation
# - other income) matches the KPI table. Seeded on purpose: a dash for FY2024 long-term borrowings (nil), finance costs
# that differ between the profit and loss statement and the cash flow statement, a wrapped closing-cash label, a
# negative operating cash flow in a profitable year, inventories doubling, and an "Ind AS 37" line above the
# contingent liabilities that must not be read as a figure.
SUMMARY_FINANCIALS = """\
3
SUMMARY FINANCIAL INFORMATION
The following tables provide summary financial information derived from our Restated Consolidated Financial Information.
Summary Statement of Assets and Liabilities
(₹ in million)
Particulars As at September 30, As at March 31,
2026 2026 2025 2024
ASSETS
Non-current assets 1,920.40 1,850.10 1,640.30 1,410.20
Current assets
Inventories 610.25 580.40 350.10 300.60
Trade Receivables 720.10 690.30 540.20 480.90
Cash and Cash Equivalents 150.35 120.45 95.20 80.10
Bank balances other than cash and cash equivalents 40.00 35.00 30.00 25.00
Other current assets 273.10 260.25 368.20 56.20
Total Assets 3,714.20 3,536.50 3,024.00 2,353.00
EQUITY AND LIABILITIES
Equity
Equity Share Capital 180.00 180.00 180.00 150.00
Other Equity 2,270.10 2,130.40 1,800.25 1,452.75
Total Equity 2,450.10 2,310.40 1,980.25 1,602.75
Liabilities
Long Term Borrowings 300.00 320.00 340.00 -
Long Term Lease Liabilities 45.20 47.80 50.10 52.30
Short Term Borrowings 410.50 380.20 250.75 210.40
Short Term Lease Liabilities 8.10 7.90 7.50 7.20
Trade Payables 380.00 360.00 300.00 330.00
Other current liabilities 120.30 110.20 95.40 150.35
Total Liabilities 1,264.10 1,226.10 1,043.75 750.25
Total Equity and Liabilities 3,714.20 3,536.50 3,024.00 2,353.00
Summary Statement of Profit and Loss
(₹ in million)
Particulars Six months ended September 30, 2026 Fiscal 2026 Fiscal 2025 Fiscal 2024
Revenue from Operations 1,520.30 2,880.60 2,410.15 2,005.40
Other Income 19.80 35.20 23.05 16.50
Total Income 1,540.10 2,915.80 2,433.20 2,021.90
Finance Costs 28.40 52.60 41.30 35.80
Depreciation and Amortisation Expense 49.50 100.60 87.10 101.60
Restated Profit before tax 187.50 442.30 505.40 281.20
Restated Profit for the
period/year 139.70 330.15 377.50 210.45
Summary Statement of Cash Flows
(₹ in million)
Particulars Six months ended September 30, 2026 Fiscal 2026 Fiscal 2025 Fiscal 2024
Restated Profit before tax 187.50 442.30 505.40 281.20
Adjustments for:
Depreciation and Amortisation Expense 49.50 100.60 87.10 101.60
Finance Costs 27.90 51.80 40.10 34.20
Net cash (used in) / generated from operating activities (85.20) (120.40) 210.30 180.50
Net cash used in investing activities (60.10) (150.20) (180.40) (120.30)
Net cash from / (used in) financing activities 175.20 295.85 (14.80) (50.10)
Net increase / (decrease) in cash and cash equivalents 29.90 25.25 15.10 10.10
Cash and cash equivalents at the beginning of the period/year 120.45 95.20 80.10 70.00
Cash and cash equivalents at the end of the
period/year 150.35 120.45 95.20 80.10
Summary of Contingent Liabilities
The following table sets forth a summary of our contingent liabilities as at September 30, 2026, as disclosed in the
Restated Consolidated Financial Information in accordance with Ind AS 37:
(₹ in million)
Particulars As at September 30, 2026
Bank guarantees 210.40
Claims against the Company not acknowledged as debts 95.60
Disputed tax demands 48.00
Total 354.00
"""

GENERAL_INFORMATION = """\
4
GENERAL INFORMATION
Our Board, in its meeting held on June 25, 2026, authorised the Offer. Our Company's registered office is located at
Plot 7, Sample Industrial Estate, Pune 411 001, Maharashtra, India.
"""

CAPITAL_STRUCTURE = """\
5
CAPITAL STRUCTURE
The share capital of our Company as on the date of this Red Herring Prospectus is set forth below.
Our shareholding pattern
Category (I) Category of shareholder (II) Number of shareholders (III) Number of fully paid up Equity Shares held (IV)
Number of partly paid-up Equity Shares held (V) Number of shares underlying Depository Receipts (VI) Total number of
shares held (VII) = (IV)+(V)+(VI) Shareholding as a % of total number of shares (VIII)
(A) Promoters and Promoter Group 3 99,00,000 - - 99,00,000 55.00
(B) Public 412 75,60,000 - - 75,60,000 42.00
(C2) Shares held by Employee Trusts 1 5,40,000 - - 5,40,000 3.00
Total 416 1,80,00,000 - - 1,80,00,000 100.00
Shareholding of our Promoters, members of the Promoter Group and other Shareholders of our Company
S. No. Name of the Shareholder Pre-Offer Number of Equity Shares Pre-Offer Shareholding (in %) Post-Offer Shareholding (in %)
Promoters (A)
1. Meera Kalvani 5,400,000 30.00 [●]
2. Rohan Teskar 3,600,000 20.00 [●]
Promoter Group (B)
3. Kalvani Family Trust 900,000 5.00 [●]
Public Shareholders (C)
4. Sample Ventures Fund I 2,100,000 11.67 [●]
5. Example Capital LLP 1,260,000 7.00 [●]
Lock-in of Equity Shares allotted to Anchor Investors
50% of the Equity Shares Allotted to Anchor Investors under the Anchor Investor Portion shall be locked-in for a period
of 90 days from the date of Allotment and the remaining 50% shall be locked-in for a period of 30 days from the date of
Allotment.
"""

OBJECTS = """\
6
OBJECTS OF THE OFFER
The Offer comprises the Fresh Issue and the Offer for Sale.
The objects of the Offer are to fund capital expenditure of ₹420.00 million for a new lens-coating line at our Pune
facility, to repay ₹180.00 million of borrowings and for general corporate purposes. Our Company will not receive any
proceeds from the Offer for Sale.
"""

BASIS_1 = """\
7
BASIS FOR OFFER PRICE
The Price Band and the Offer Price will be determined by our Company, in consultation with the BRLMs. The face value of
the Equity Shares is ₹10 each and the Offer Price is 39.0 times the face value at the lower end of the Price Band.
Quantitative factors
1. Basic and Diluted Earnings per Equity Share ("EPS")
Fiscal / period ended Basic EPS (in ₹) Diluted EPS (in ₹) Weight
September 30, 2026 7.76* 7.70* -
March 31, 2026 18.34 18.20 3
March 31, 2025 20.97 20.81 2
March 31, 2024 14.03 13.95 1
* Not annualised.
2. Return on Net Worth ("RoNW")
Fiscal / period ended RoNW (%) Weight
September 30, 2026 5.87* -
March 31, 2026 15.39 3
March 31, 2025 21.07 2
March 31, 2024 13.85 1
3. Net Asset Value ("NAV") per Equity Share
Particulars NAV per Equity Share (₹)
As on September 30, 2026 136.12
As on March 31, 2026 128.36
4. Key Performance Indicators
Our KPIs for Fiscal 2024, Fiscal 2025, Fiscal 2026 and the six months ended September 30, 2026 are set out below:
Sr. No. Key Performance Indicators Units For the period ended September 30, 2026 Fiscal 2026 Fiscal 2025 Fiscal 2024
1 Revenue from Operations(1) ₹ million 1,520.30 2,880.60 2,410.15 2,005.40
2 Revenue Growth(2) % NA 19.52 20.18 15.40
3 EBITDA(3) ₹ million 245.60 560.30 610.75 402.10
4 EBITDA Margin(4) % 16.15% 19.45 25.34 20.05
5 PAT Margin(5) % 9.19% 11.46 15.66 10.49
6 ROCE(6) % 7.12%* 18.20 24.10 17.65
7 ROE(7) % 5.87%* 15.39 21.07 13.85
Notes:
(1) Revenue from operations as per the Restated Consolidated Financial Information.
"""

BASIS_2 = """\
8
Industry Peer Group P/E ratio
Particulars P/E ratio
Highest 64.20
Lowest 28.50
Average 45.78
Comparison of accounting ratios with listed industry peers
Name of the Company Standalone / Consolidated Revenue from Operations (₹ in million) Face Value per Equity Share (₹)
Closing price as on October 16, 2026 P/E EPS (Basic) (₹) EPS (Diluted) (₹) RoNW (%) NAV (₹ per share)
Our Company Consolidated 2,880.60 10.00 NA NA 18.34 18.20 15.39 128.36
Sample Lenses Limited Consolidated 4,120.50 10.00 812.40 44.64 18.30 18.20 16.10 120.45
Example Photonics Limited Standalone 2,310.75 5.00 455.10 28.50 16.05 15.97 12.40 98.30
Demo Vision Systems
Limited Consolidated 6,540.20 2.00 1,926.00 64.20 30.10 30.00 22.75 140.10
Source: All the financial information for listed industry peers is sourced from their public filings.
"""

HISTORY = """\
9
SECTION IV - ABOUT OUR COMPANY
HISTORY AND CERTAIN CORPORATE MATTERS
Brief history of our Company
Our Company was originally incorporated as "Demo Optics Private Limited" as a private limited company under the Companies
Act, 1956, pursuant to a certificate of incorporation dated March 5, 2012, issued by the Registrar of Companies,
Maharashtra at Mumbai. Our Company was converted into a public limited company and its name was changed to "Demo Optics
Limited" pursuant to a fresh certificate of incorporation dated May 2, 2026.
"""

MANAGEMENT = """\
10
OUR MANAGEMENT
As of the date of this Red Herring Prospectus, our Board has six Directors, comprising two Executive Directors, one
Non-Executive Director and three Independent Directors.
The following table sets forth details regarding our Board as on the date of this Red Herring Prospectus:
Sr. No. Name, designation, address, occupation, date of birth, term, period of directorship and DIN Age Directorships
1. Meera Kalvani
Designation: Chairperson and Managing Director
Address: 14 Sample Lane, Kothrud, Pune 411 038, Maharashtra, India
Occupation: Business
Date of birth: January 1, 1975
Term: Five years with effect from April 1, 2025
Period of directorship: Since March 5, 2012
DIN: 01234567
51 Nil
2. Rohan Teskar
Designation: Whole-time Director and Chief Technology
Officer
Address: 22 Example Road, Baner, Pune 411 045, Maharashtra, India
Occupation: Business
Date of birth: February 2, 1980
Period of directorship: Since June 1, 2014
DIN: 02345678
46 Nil
3. Nikhil Varadan
Designation: Non-Executive Director*
Address: 3 Demo Towers, Andheri East, Mumbai 400 069, Maharashtra, India
Period of directorship: Since August 10, 2021
DIN: 03456789
4. Farah Quadri
Designation: Independent Director
Address: 9 Fiction Street, Aundh, Pune 411 007, Maharashtra, India
Period of directorship: Since April 1, 2026
5. Suresh Pallikal
Designation: Independent Director
Address: 41 Placeholder Avenue, Kochi 682 016, Kerala, India
Period of directorship: Since April 1, 2026
6. Latha Moorthy
Designation: Independent Director
Address: 5 Invented Colony, Chennai 600 020, Tamil Nadu, India
Period of directorship: Since April 1, 2026
* Nominee of Sample Ventures Fund I.
"""

PROMOTERS = """\
11
OUR PROMOTERS AND PROMOTER GROUP
Our Promoters are Meera Kalvani and Rohan Teskar. Our Promoters together hold 9,000,000 Equity Shares, representing 50.00%
of the pre-Offer equity share capital of our Company.
"""

LITIGATION = """\
12
SECTION VI - LEGAL AND OTHER INFORMATION
OUTSTANDING LITIGATION AND MATERIAL DEVELOPMENTS
Except as stated below, there are no outstanding criminal proceedings, actions by statutory or regulatory authorities,
claims related to direct or indirect tax matters or other material litigation involving our Company, our Promoters,
our Subsidiaries or our Directors.
"""

REGULATORY = """\
13
SECTION VI - OTHER REGULATORY AND STATUTORY DISCLOSURES
Authority for the Offer
Approvals from the Selling Shareholders
Each of the Selling Shareholders has, severally and not jointly, confirmed and approved the inclusion of its respective
portion of the Offered Shares in the Offer for Sale, as set out below:
Selling Shareholders Number of Offered Shares Date of consent letter Date of board resolution
Meera Kalvani Up to 1,000,000 Equity Shares bearing face value of ₹10 each July 1, 2026 Not applicable
Rohan Teskar Up to 500,000 Equity Shares bearing face value of ₹10 each July 1, 2026 Not applicable
Kalvani Family
Trust Up to 300,000 Equity Shares bearing face value of ₹10 each July 2, 2026 June 30, 2026
Sample Ventures Fund I Up to 1,500,000 Equity Shares bearing face value of ₹10 each July 3, 2026 June 28, 2026
Example Capital LLP* Up to 700,000 Equity Shares bearing face value of ₹10 each July 3, 2026 June 29, 2026
* Acting through its designated partner.
In-principle listing approvals
Our Company has received in-principle approvals from BSE and NSE for the listing of the Equity Shares pursuant to letters
each dated September 25, 2026.
Prohibition by the Securities and Exchange Board of India, Reserve Bank of India or other Governmental Authorities
Our Company, Promoters, members of the Promoter Group, Directors and Selling Shareholders are not prohibited from accessing
the capital market or debarred from buying, selling or dealing in securities under any order or direction.
Eligibility for the Offer
Our Company is eligible to undertake the Offer in accordance with the eligibility criteria provided in Regulation 6(1) of
the SEBI ICDR Regulations. Further, (1) none of our Company, Promoters or Directors have been declared as Wilful
Defaulters or Fraudulent Borrowers; (2) none of our Promoters or Directors have been declared as a Fugitive Economic
Offender.
"""

OFFER_STRUCTURE = """\
14
SECTION VII - OFFER INFORMATION
OFFER STRUCTURE
The Offer is being made through the Book Building Process. Not more than 50% of the Net Offer shall be available for
allocation to QIBs, not less than 15% to Non-Institutional Bidders and not less than 35% to Retail Individual Bidders.
"""

# The narrative sections come last so that the printed numbers of the pages above stay as they were; the contents page
# lists them where an offer document prints them. Seeded on purpose: a forward-looking disclaimer above the overview, a
# figure caption inside it, a section title followed straight away by its first item, a bold-looking table row under the
# strengths, a past trend, a global forecast and a forecast that names India only at its end (none is an outlook for
# the Indian market), and one sentence on the economy as a whole.
INDUSTRY_OVERVIEW = """\
15
INDUSTRY OVERVIEW
Unless otherwise indicated, the information in this section is derived from an industry report titled "Assessment of
the Indian Precision Optics Market" dated August 2026 prepared by Sample Research Private Limited, which has been
commissioned and paid for by our Company exclusively for the purposes of the Offer.
Indian Economy
India's real GDP is expected to grow by 6.5% in Fiscal 2027, supported by public investment and steady household
consumption.
Indian Precision Optics Market
The Indian precision optics market grew at a CAGR of 9.8% between Fiscal 2021 and Fiscal 2026, to an estimated size of
₹48.0 billion. The Indian precision optics market is expected to grow at a CAGR of 11.5% between Fiscal 2026 and
Fiscal 2031, driven by defence modernisation and the automation of industrial inspection.
India's defence optics segment is projected to reach ₹21.0 billion by Fiscal 2031, growing at a CAGR of 13.2% over the
period.
Global Optics Market
The global optics market is expected to grow at a CAGR of 6.0% between Fiscal 2026 and Fiscal 2031, with the fastest
growth expected in Asia, led by China, Japan, South Korea and India.
"""

OUR_BUSINESS = """\
16
OUR BUSINESS
Some of the information in this section, including information on our plans and strategies, contains forward-looking
statements that involve risks and uncertainties.
Overview
We design and manufacture precision optical lenses, lens assemblies and optical coatings for defence, industrial
inspection and medical imaging customers in India and overseas. Our products are made at our facility in Pune, which
houses our lens-grinding, polishing, coating and assembly lines.
We supply our products to 140 customers, including defence public sector undertakings, system integrators and original
equipment manufacturers. Our revenue from operations grew from ₹2,005.40 million in Fiscal 2024 to ₹2,880.60 million
in Fiscal 2026.
The map below shows the states in which our customers and our distribution partners are located as of this date.
Our Competitive Strengths
In-house design and coating capability across the optical value chain
We design lenses and develop coatings in-house, which lets us deliver custom assemblies to our customers quickly.
Long-standing relationships with defence and industrial customers
Our ten largest customers have worked with us for more than eight years on average.
Revenue from repeat customers
Particulars Fiscal 2026 Fiscal 2025 Fiscal 2024
Share of revenue (%) 84.10 81.30 79.60
A skilled workforce and a quality system certified to international standards.
Our quality system is certified to ISO 9001:2015 and our testing laboratory to ISO/IEC 17025:2017.
Our Business Strategies
We intend to pursue the following strategies to grow our business.
Expand coating capacity at our Pune facility
We intend to add a new lens-coating line at our Pune facility, funded in part from the Net Proceeds.
Grow exports to Europe and South-East Asia
We plan to appoint distributors in four new countries over the next three years.
"""

PAGES = (COVER, COVER_2, CONTENTS, RISK_FACTORS, THE_OFFER, SUMMARY_FINANCIALS, GENERAL_INFORMATION, CAPITAL_STRUCTURE,
         OBJECTS, BASIS_1, BASIS_2, HISTORY, MANAGEMENT, PROMOTERS, LITIGATION, REGULATORY, OFFER_STRUCTURE,
         INDUSTRY_OVERVIEW, OUR_BUSINESS)
PDF_OFFSET = 3  # pdf page = printed page + 3 (two cover pages and the contents page carry no number)
# The lines an offer document sets in bold on the narrative pages: section titles, list headings, the numbered risk
# factors, and one table header (bold, but a table's row, never a list item). A PDF made from the pages sets these in
# a bold face, so the reader can be tested both ways: by the fonts and by the shape of the lines.
BOLD_LINES = frozenset({
    "SECTION II - RISK FACTORS", "RISK FACTORS", "Internal Risk Factors",
    "1. We depend on a few customers in the defence and industrial segments for a large share of our revenue, and the loss",
    "of any of them could reduce our revenue and profitability.",
    "2. All our manufacturing takes place at one facility in Pune, and any disruption there could affect our operations.",
    "3. We import a part of our optical glass, and changes in its price, in duties or in supply could increase our costs.",
    "12. There are outstanding legal proceedings involving our Company and our Promoters.",
    "INDUSTRY OVERVIEW", "Indian Economy", "Indian Precision Optics Market", "Global Optics Market",
    "OUR BUSINESS", "Overview", "Our Competitive Strengths",
    "In-house design and coating capability across the optical value chain",
    "Long-standing relationships with defence and industrial customers", "Revenue from repeat customers",
    "Particulars Fiscal 2026 Fiscal 2025 Fiscal 2024",
    "A skilled workforce and a quality system certified to international standards.",
    "Our Business Strategies", "Expand coating capacity at our Pune facility", "Grow exports to Europe and South-East Asia",
})
ADDRESS_FRAGMENTS = ("Sample Lane", "Example Road", "Demo Towers", "Fiction Street", "Placeholder Avenue", "Invented Colony",
                     "January 1, 1975", "February 2, 1980", "01234567", "02345678", "03456789")


def demo_rhp_pages(replace: dict[str, str] | None = None, *, drop: tuple[int, ...] = ()) -> list[str]:
    """The pages, with optional text replacements (each must hit exactly once) and dropped pdf pages (1-based)."""
    pages = [p for i, p in enumerate(PAGES, start=1) if i not in drop]
    for old, new in (replace or {}).items():
        hits = sum(page.count(old) for page in pages)
        if hits != 1:
            raise AssertionError(f"replacement {old!r} matches {hits} times")
        pages = [page.replace(old, new) for page in pages]
    return pages
