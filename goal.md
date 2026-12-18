# SInternet Usage Monitoring Service
### Description
- In this challenge we want you to plan, develop & document an ideal HTTP service for
Internet Usage Monitoring Service - a reusable service which returns internet usage analytics
for different users using the HTTP APIs exposed by the service.

- Choose the right techstack to build the service (e.g. frameworks or databases)
- Design & document the HTTP APIs (OpenAPI 3.0 or a Postman collection)
- Use appropriate database model (or schemas) to deliver high performance
- Cover all requirements
- Use this dataset -
https://drive.google.com/file/d/1RaQtSLDRsf74ZSKzZoR0IC1K_pbNSjgy/view?usp=sha
ring


## Requirements
1. A script which ingests the provided dataset in this challenge into the service’s
database (where the upload and download columns represent data in Kilobits unit)
2. A paginated HTTP API to list top users by their overall internet usage in the last 30
days, while returning also the usage in the last 1 day, 7 days & 30 days (more
details in Annexure 1 on page 2)
3. A user-details HTTP API to search users by their exact name and return their
internet usage consumption details with respect to the provided timestamp (more
details in Annexure 2 on page 3)
4. 100% unit-tests coverage for both APIs and ingestion-script
5. A readme for the service with clear instructions for project setup, run tests & start
the service etc
Non-functional Requirements
1. High performance (Fast response time, Low DB calls, Optimal space & time complexity)
2. Error handling
3. Unit-tests should cover all general cases, branches & edge cases
4. Clean code
5. Code optimised for readability
6. Feel free to get-in-touch with the team for any discussion or clarification


---
Rules:
- use uv ruff for linting
- use uv ty for type checking
- use pydantic for request, response objects
- use typer ingest.py run "file_path" for loading data