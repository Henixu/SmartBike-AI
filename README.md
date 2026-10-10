# SmartBike AI

SmartBike AI is a smart bike rental platform. Users can find, reserve, pay for,
and rent bikes online. The platform also uses machine learning to predict bike
demand and help administrators move bikes between stations before shortages
happen.

## Project Idea

The main workflow is:

**Predict demand -> prepare the fleet -> reserve a bike -> manage the rental -> analyze the data**

The first version uses simulated stations and bikes because the Kaggle Bike
Sharing Demand dataset does not contain station-level data.

## Main Goals

- Let customers create accounts and rent bikes online.
- Show stations and available bikes on a map.
- Support reservations, test payments, and rental tracking.
- Let customers start and finish rentals and view their history.
- Predict future bike demand with a machine learning model.
- Recommend bike transfers between stations with shortages and surpluses.
- Give administrators dashboards, charts, alerts, and fleet management tools.

## User Roles

### Customer

- Register, log in, and manage a profile.
- View stations and available bikes.
- Search by station, date, time, and rental duration.
- Reserve and pay for a bike.
- Start a rental with a button or a bike QR code.
- End a rental and see the real rental duration.
- View rental history, payments, spending, and personal statistics.

### Administrator

- Manage users, stations, bikes, prices, reservations, and payments.
- Monitor bike availability and station capacity.
- View business statistics and charts.
- View demand predictions and allocation recommendations.
- Run or update the machine learning model.
- Monitor shortages, low demand, and bikes requiring maintenance.

### Internal ML System

- Predict demand for a given time and station.
- Detect possible shortages or surpluses.
- Create fleet transfer recommendations and alerts.

### Payment Service

The payment service is an external sandbox or test provider. SmartBike AI only
stores the required payment information: amount, status, and transaction
reference.

## Main Features

### Customer Features

1. Account registration, login, logout, and profile management.
2. Station list and interactive map using Leaflet and OpenStreetMap.
3. Bike search by station, date, time, and duration.
4. Bike reservation with automatic price calculation.
5. Online payment through a test payment provider.
6. Rental start by button or QR code scan.
7. Rental end with automatic real-duration calculation.
8. Rental and payment history with customer statistics.
9. Notifications for confirmations, reminders, successful payments, and high demand.

### Administrator Features

1. CRUD management for stations, bikes, users, and prices.
2. Reservation and payment monitoring.
3. Dashboard showing total, available, rented, and reserved bikes.
4. Daily rental and revenue statistics.
5. Charts for demand by hour, day, and month.
6. Charts comparing real demand with predicted demand.
7. Machine learning model management and prediction review.
8. Smart allocation recommendations and operational alerts.

## Machine Learning

The model predicts the number of bikes that will be requested (`count`). It can
use the following inputs:

- Hour, day, month, and season
- Temperature and perceived temperature
- Humidity and wind speed
- Holiday and working-day information
- Weather conditions

The project compares several models:

- Linear Regression as a baseline
- Decision Tree
- Random Forest
- Gradient Boosting
- XGBoost or LightGBM, when available

Models are compared with the **RMSLE** metric. The best model is saved as
`bike_demand_model.pkl` and loaded by Django with `joblib`.

### Smart Allocation Rule

When predicted demand is higher than the number of available bikes:

1. Calculate the shortage.
2. Find another station with a predicted surplus.
3. Recommend moving bikes from the surplus station to the shortage station.

Example: if Station A expects 25 requests and has 5 bikes, it has a shortage of
20 bikes. If Station B has 35 bikes but expects only 12 requests, the system can
recommend transferring bikes from Station B to Station A.

### Alerts

- **Shortage:** predicted demand is higher than available bikes.
- **Low demand:** many bikes are expected to remain unused.
- **Maintenance:** a bike needs an intervention.

## Business Rules

### Bike Statuses

`AVAILABLE`, `RESERVED`, `RENTED`, `MAINTENANCE`, `UNAVAILABLE`

### Reservation and Rental Flow

1. A reservation becomes `CONFIRMED` only after a payment is `PAID`.
2. After confirmation, the bike becomes `RESERVED`.
3. When the rental starts, the bike becomes `RENTED` and the rental becomes `ACTIVE`.
4. When the rental ends, the rental becomes `COMPLETED` and the bike becomes `AVAILABLE`.
5. A bike cannot be reserved twice during the same time slot.
6. Each bike belongs to one station, and each station has a maximum capacity.

### Payment Statuses

`PENDING`, `PAID`, `FAILED`, `REFUNDED`

## Technology Stack

| Area | Technology |
| --- | --- |
| Backend | Django and Django REST Framework |
| Frontend | Django Templates, Bootstrap, and JavaScript |
| Database | PostgreSQL |
| Machine learning | Python, Pandas, NumPy, Scikit-learn, Joblib |
| Charts | Chart.js |
| Maps | Leaflet and OpenStreetMap |
| Payments | Sandbox payment provider |
| QR codes | Python QR code library |
| Deployment | Render, Railway, or VPS |

## Core Data Model

The main entities are:

- **User:** customer or administrator account.
- **Station:** name, address, location, capacity, and status.
- **Bike:** reference, type, status, hourly price, battery level, and station.
- **Reservation:** customer, bike, start time, end time, duration, price, and status.
- **Payment:** amount, currency, method, transaction reference, and status.
- **Rental:** start time, end time, real duration, total price, and status.
- **Prediction:** station, prediction date, predicted demand, and model version.
- **Notification:** message, type, recipient, and send date.

## Project Roadmap

| Sprint | Deliverable |
| --- | --- |
| 1 | Machine learning analysis, cleaning, features, and model selection |
| 2 | Database setup |
| 3 | Authentication and user roles |
| 4 | Station and bike management |
| 5 | Reservations |
| 6 | Test payments |
| 7 | Rental start and end |
| 8 | Machine learning integration with Django |
| 9 | Dashboard and charts |
| 10 | Smart allocation and alerts |
| 11 | QR codes and notifications |
| 12 | Testing and deployment |

## Expected Result

SmartBike AI should provide a complete bike rental experience for customers and
a practical fleet management tool for administrators. Its machine learning
features help the operator anticipate demand, reduce station shortages, and
make better use of the available bikes.