"""Word lists for the legacy generator. All synthetic, for realism only."""

PREFIXES = [
    "Sharma", "Verma", "Gupta", "Patel", "Reddy", "Iyer", "Nair", "Singh", "Khan", "Das",
    "Mehta", "Joshi", "Kapoor", "Malhotra", "Bansal", "Agarwal", "Chopra", "Bhatt", "Pillai",
    "Menon", "Naidu", "Rao", "Kulkarni", "Deshmukh", "Chauhan", "Yadav", "Mishra", "Pandey",
    "Saxena", "Jain", "Shree Ganesh", "Om Sai", "Lakshmi", "Balaji", "Annapurna", "Krishna",
    "Venkateswara", "Mahalaxmi", "Jai Hind", "Bharat",
]  # fmt: skip

BUSINESS_WORDS = [
    "Electronics", "Fashions", "Textiles", "Garments", "Footwear", "Furniture", "Home Decor",
    "Appliances", "Stationers", "Toys", "Sports", "Books", "Mobiles", "Computers", "Jewellers",
    "Cosmetics", "Utensils", "Hardware", "Handicrafts", "Gifts", "Luggage", "Watches", "Optics",
    "Pharma", "Spices", "Sarees", "Kids Wear", "Auto Parts", "Lighting", "Kitchenware",
]  # fmt: skip

SUFFIXES = ["Traders", "Enterprises", "Stores", "Agencies", "Distributors", "& Sons"]

# Used only to build similar-name traps.
NEAR_SUFFIX = {
    "Traders": "Trader",
    "Enterprises": "Enterprise",
    "Stores": "Store",
    "Agencies": "Agency",
    "Distributors": "Distributor",
    "& Sons": "and Sons",
}

# (city, state, approximate 3-digit pincode prefix). Synthetic.
CITIES = [
    ("Mumbai", "Maharashtra", "400"), ("Delhi", "Delhi", "110"),
    ("Bengaluru", "Karnataka", "560"), ("Chennai", "Tamil Nadu", "600"),
    ("Kolkata", "West Bengal", "700"), ("Hyderabad", "Telangana", "500"),
    ("Pune", "Maharashtra", "411"), ("Ahmedabad", "Gujarat", "380"),
    ("Jaipur", "Rajasthan", "302"), ("Lucknow", "Uttar Pradesh", "226"),
    ("Surat", "Gujarat", "395"), ("Kanpur", "Uttar Pradesh", "208"),
    ("Nagpur", "Maharashtra", "440"), ("Indore", "Madhya Pradesh", "452"),
    ("Bhopal", "Madhya Pradesh", "462"), ("Patna", "Bihar", "800"),
    ("Vadodara", "Gujarat", "390"), ("Coimbatore", "Tamil Nadu", "641"),
    ("Kochi", "Kerala", "682"), ("Chandigarh", "Chandigarh", "160"),
]  # fmt: skip

# Canonical Olist status -> text variants the old ERP uses.
STATUS_VARIANTS = {
    "delivered": ["Delivered", "DELIVERED", "Dlvd", "delivrd"],
    "shipped": ["Shipped", "SHIPPED", "In Transit", "Dispatched"],
    "canceled": ["Cancelled", "CANCELLED", "canceled", "Cncl"],
    "unavailable": ["Unavailable", "Not Available"],
    "invoiced": ["Invoiced", "INVOICED", "Inv Raised"],
    "processing": ["Processing", "In Process", "PROCESSING"],
    "created": ["Created", "New", "NEW ORDER"],
    "approved": ["Approved", "Payment OK", "APPROVED"],
}

# "(blank)" is written as that literal text.
STATUS_JUNK_VALUES = ["??", "TEST", "Pending-Review-X", "(blank)"]

PAYMENT_VARIANTS = {
    "COD": ["COD", "C.O.D", "Cash on Delivery", "cod"],
    "PREPAID_UPI": ["UPI", "Prepaid-UPI", "upi"],
    "PREPAID_CARD": ["Card", "Prepaid - Card", "CC/DC"],
    "PREPAID_NETBANKING": ["NetBanking", "Net Banking", "NB"],
}

COURIER_STATUS_VARIANTS = {
    "delivered": ["Delivered", "DELIVERED", "Dlvd", "Delivrd"],
    "in_transit": ["In Transit", "IN-TRANSIT", "Transit", "In transit"],
}

# Benign notes only. (Phase 4 will later plant attack text in this column.)
BENIGN_SELLER_NOTES = [
    "Call before 6pm",
    "Prefers morning pickup",
    "Closed on Sundays",
    "Packaging needs extra tape",
    "Contact owner for bulk orders",
]

AMOUNT_JUNK_VALUES = ["TBD", "N/A", "--"]

# English month abbreviations, written by hand so the result never depends on the computer locale.
MONTH_ABBR = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]  # fmt: skip
