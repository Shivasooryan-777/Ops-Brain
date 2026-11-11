# PRELIMINARY PROFILE: informational only. This is NOT the official label code (that is built in Phase 2).

## Tables

### olist_customers_dataset

Rows: 99441

| column | null or empty |
|---|---|
| customer_id | 0 |
| customer_unique_id | 0 |
| customer_zip_code_prefix | 0 |
| customer_city | 0 |
| customer_state | 0 |

### olist_geolocation_dataset

Rows: 1000163

| column | null or empty |
|---|---|
| geolocation_zip_code_prefix | 0 |
| geolocation_lat | 0 |
| geolocation_lng | 0 |
| geolocation_city | 0 |
| geolocation_state | 0 |

### olist_order_items_dataset

Rows: 112650

| column | null or empty |
|---|---|
| order_id | 0 |
| order_item_id | 0 |
| product_id | 0 |
| seller_id | 0 |
| shipping_limit_date | 0 |
| price | 0 |
| freight_value | 0 |

### olist_order_payments_dataset

Rows: 103886

| column | null or empty |
|---|---|
| order_id | 0 |
| payment_sequential | 0 |
| payment_type | 0 |
| payment_installments | 0 |
| payment_value | 0 |

### olist_order_reviews_dataset

Rows: 99224

| column | null or empty |
|---|---|
| review_id | 0 |
| order_id | 0 |
| review_score | 0 |
| review_comment_title | 87658 |
| review_comment_message | 58256 |
| review_creation_date | 0 |
| review_answer_timestamp | 0 |

### olist_orders_dataset

Rows: 99441

| column | null or empty |
|---|---|
| order_id | 0 |
| customer_id | 0 |
| order_status | 0 |
| order_purchase_timestamp | 0 |
| order_approved_at | 160 |
| order_delivered_carrier_date | 1783 |
| order_delivered_customer_date | 2965 |
| order_estimated_delivery_date | 0 |

### olist_products_dataset

Rows: 32951

| column | null or empty |
|---|---|
| product_id | 0 |
| product_category_name | 610 |
| product_name_lenght | 610 |
| product_description_lenght | 610 |
| product_photos_qty | 610 |
| product_weight_g | 2 |
| product_length_cm | 2 |
| product_height_cm | 2 |
| product_width_cm | 2 |

### olist_sellers_dataset

Rows: 3095

| column | null or empty |
|---|---|
| seller_id | 0 |
| seller_zip_code_prefix | 0 |
| seller_city | 0 |
| seller_state | 0 |

### product_category_name_translation

Rows: 71

| column | null or empty |
|---|---|
| product_category_name | 0 |
| product_category_name_english | 0 |

## Orders profile

### Orders by status

| order_status | orders |
|---|---|
| delivered | 96478 |
| shipped | 1107 |
| canceled | 625 |
| unavailable | 609 |
| invoiced | 314 |
| processing | 301 |
| created | 5 |
| approved | 2 |

### Dates

| measure | value |
|---|---|
| total orders | 99441 |
| earliest purchase | 2016-09-04 21:15:19 |
| latest purchase | 2018-10-17 17:30:18 |
| orders with a delivered date | 96476 |
| orders with a promised date | 99441 |
| unparseable purchase values | 0 |
| unparseable delivered values | 0 |
| unparseable promised values | 0 |

### Late orders (rule 6.1, among delivered orders with a promised date)

| measure | value |
|---|---|
| late (delivered date after promised date) | 6535 |
| not late | 89941 |
| percent late | 6.77 |
| days early, 25th percentile (positive = early, negative = late) | 7.0 |
| days early, median | 12.0 |
| days early, 75th percentile | 17.0 |
| impossible records (delivered earlier than purchase) | 0 |

### Orders per month (by purchase date)

| month | orders |
|---|---|
| 2016-09 | 4 |
| 2016-10 | 324 |
| 2016-12 | 1 |
| 2017-01 | 800 |
| 2017-02 | 1780 |
| 2017-03 | 2682 |
| 2017-04 | 2404 |
| 2017-05 | 3700 |
| 2017-06 | 3245 |
| 2017-07 | 4026 |
| 2017-08 | 4331 |
| 2017-09 | 4285 |
| 2017-10 | 4631 |
| 2017-11 | 7544 |
| 2017-12 | 5673 |
| 2018-01 | 7269 |
| 2018-02 | 6728 |
| 2018-03 | 7211 |
| 2018-04 | 6939 |
| 2018-05 | 6873 |
| 2018-06 | 6167 |
| 2018-07 | 6292 |
| 2018-08 | 6512 |
| 2018-09 | 16 |
| 2018-10 | 4 |

### Daily orders in November 2017

| day | orders |
|---|---|
| 2017-11-01 | 111 |
| 2017-11-02 | 124 |
| 2017-11-03 | 143 |
| 2017-11-04 | 111 |
| 2017-11-05 | 144 |
| 2017-11-06 | 193 |
| 2017-11-07 | 160 |
| 2017-11-08 | 175 |
| 2017-11-09 | 191 |
| 2017-11-10 | 165 |
| 2017-11-11 | 159 |
| 2017-11-12 | 174 |
| 2017-11-13 | 205 |
| 2017-11-14 | 192 |
| 2017-11-15 | 186 |
| 2017-11-16 | 226 |
| 2017-11-17 | 197 |
| 2017-11-18 | 149 |
| 2017-11-19 | 158 |
| 2017-11-20 | 230 |
| 2017-11-21 | 228 |
| 2017-11-22 | 201 |
| 2017-11-23 | 283 |
| 2017-11-24 | 1176 |
| 2017-11-25 | 499 |
| 2017-11-26 | 391 |
| 2017-11-27 | 403 |
| 2017-11-28 | 380 |
| 2017-11-29 | 323 |
| 2017-11-30 | 267 |

### Five busiest days overall

| day | orders |
|---|---|
| 2017-11-24 | 1176 |
| 2017-11-25 | 499 |
| 2017-11-27 | 403 |
| 2017-11-26 | 391 |
| 2017-11-28 | 380 |

## Items marked [VERIFY] in the master document

| item | finding |
|---|---|
| Olist size and dates (~100k orders, 2016 to 2018) | Computed: 99441 orders; purchases from 2016-09-04 21:15:19 to 2018-10-17 17:30:18. |
| Promised date may be generous; how early do typical orders arrive | Computed: median 12.0 days early; 6.77 percent late. |
| Black Friday 2017 appears in the data (2017-11-24) | Computed: 1176 orders on 2017-11-24; busiest day overall is 2017-11-24 with 1176. |
| Olist licence is non-commercial | cannot be verified from the data; owner must check |
| Indian datasets lack delivery timestamps | cannot be verified from the data; owner must check |

