# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "python-dotenv",
#     "requests",
#     "pandas",
#     "fastapi",
#     "uvicorn",
# ]
# ///
import json
import requests
import base64
import logging
from dotenv import load_dotenv
import os
import pandas as pd
import io
import argparse
from fastapi import FastAPI
import uvicorn


# Load environment variables from .env file
load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
# Configuration
API_URL = os.getenv("API_URL")
USERNAME = os.getenv("LIME_USERNAME")
PASSWORD = os.getenv("PASSWORD")
SURVEYS_CONFIG = os.getenv("SURVEYS", "")
EXPORT_FORMAT = "csv"  # or "csv", "xls", "pdf", etc.
OUTPUT_FILE = f"survey_responses.{EXPORT_FORMAT}"

# Parse survey configurations
def parse_surveys_config():
    surveys = {}
    if SURVEYS_CONFIG:
        for survey_pair in SURVEYS_CONFIG.split(","):
            print(survey_pair)
            if ":" in survey_pair:
                survey_id, survey_name = survey_pair.strip().split(":", 1)
                surveys[survey_id.strip()] = survey_name.strip()
                print(survey_id, survey_name)
    return surveys

SURVEYS = parse_surveys_config()
print(SURVEYS)

# Step 1: Get session key
def get_session_key():
    logging.info("Requesting session key...")
    payload = {
        "method": "get_session_key",
        "params": [USERNAME, PASSWORD],
        "id": 1,
        "jsonrpc": "2.0"
    }
    logging.debug(f"Payload for session key: {payload}")
    response = requests.post(API_URL, json=payload).json()
    logging.debug(f"Response for session key: {response}")
    if 'result' not in response:
        logging.error(f"Login failed: {response}")
        raise Exception(f"Login failed: {response}")
    logging.info("Session key obtained.")
    return response["result"]

# Step 2: Get survey participants
def list_participants(session_key, survey_id, start=0, limit=1000, unused=False, attributes=False, conditions=None):
    logging.info(f"Getting survey participants for survey {survey_id}...")
    payload = {
        "method": "list_participants",
        "params": [
            session_key,       # Session key
            survey_id,         # Survey ID
            start,             # Start index
            limit,             # Number of participants to return
            unused,            # If true, get unused tokens only
            attributes,        # Extended attributes
            conditions or []   # Optional conditions
        ],
        "id": 2,
        "jsonrpc": "2.0"
    }
    logging.debug(f"Payload for list_participants: {payload}")
    response = requests.post(API_URL, json=payload).json()
    logging.debug(f"Response for list_participants: {response}")
    if 'result' not in response:
        logging.error(f"Getting participants failed: {response}")
        raise Exception(f"Getting participants failed: {response}")
    logging.info("Survey participants retrieved successfully.")
    return response["result"]

# Step 3: Create token to name mapping
def create_token_name_mapping(session_key, survey_id):
    logging.info(f"Creating token to participant name mapping for survey {survey_id}...")
    participants = list_participants(session_key, survey_id)
    token_mapping = {}
    
    for participant in participants:
        if isinstance(participant, dict):
            token = participant.get('token', '')
            participant_info = participant.get('participant_info', {})
            firstname = participant_info.get('firstname', '')
            lastname = participant_info.get('lastname', '')
            email = participant_info.get('email', '')
            
            # Create full name from firstname and lastname
            full_name = f"{firstname} {lastname}".strip()
            if not full_name:
                full_name = email or f"Participant {token}"
            
            token_mapping[token] = full_name
    
    logging.info(f"Created mapping for {len(token_mapping)} participants.")
    return token_mapping

# Step 4: Export responses
def export_responses(session_key, survey_id):
    logging.info(f"Exporting responses from survey {survey_id}...")
    payload = {
        "method": "export_responses",
        "params": [
            session_key,       # Session key
            survey_id,         # Survey ID
            EXPORT_FORMAT,     # Document type
            "en",              # Language (optional)
            "all",             # Completion status
            "code",            # Heading type
            "short",           # Response type
            None,              # From response ID
            None,              # To response ID
            None,              # Fields to export
            {                  # Additional options
                "convertY": "Yes",
                "convertN": "No",
                "headerSpacesToUnderscores": True
            }
        ],
        "id": 2,
        "jsonrpc": "2.0"
    }
    logging.debug(f"Payload for export_responses: {payload}")
    response = requests.post(API_URL, json=payload).json()
    logging.debug(f"Response for export_responses: {response}")
    if 'result' not in response:
        logging.error(f"Export failed: {response}")
        raise Exception(f"Export failed: {response}")
    logging.info("Survey responses exported successfully.")
    return base64.b64decode(response["result"])

# Step 3: Release session
def release_session_key(session_key):
    logging.info("Releasing session key...")
    payload = {
        "method": "release_session_key",
        "params": [session_key],
        "id": 4,
        "jsonrpc": "2.0"
    }
    logging.debug(f"Payload for release_session_key: {payload}")
    response = requests.post(API_URL, json=payload)
    logging.debug(f"Response for release_session_key: {response.text}")

# Grafana Integration - FastAPI Server
app = FastAPI(title="LimeSurvey Grafana Integration", version="1.0.0")

@app.get("/")
async def health_check():
    """Health check endpoint for Grafana datasource testing"""
    return {"status": "ok", "message": "LimeSurvey Grafana Integration is running"}

@app.get("/data")
async def get_data(survey: str):
    """Get survey data by ID as JSON structured for Grafana Infinity Datasource"""
    key = None
    try:
        key = get_session_key()
        
        # Create token to name mapping for this survey
        token_mapping = create_token_name_mapping(key, survey)
        
        # Export survey responses
        data = export_responses(key, survey)
        
        # Process CSV to add participant names and survey info
        csv_data = data.decode('utf-8')
        df = pd.read_csv(io.StringIO(csv_data), delimiter=";")

        # Add survey metadata columns
        df['survey_id'] = survey
        df['survey_name'] = f"Survey_{survey}"
        
        # Add participant name column
        if 'token' in df.columns:
            df['participant_name'] = df['token'].map(token_mapping).fillna('Unknown')
        else:
            df['participant_name'] = 'Unknown'
        
        # Handle NaN values before converting to JSON
        df = df.fillna('')

        # Filter out records with empty submitdate
        if 'submitdate' in df.columns:
            df = df[df['submitdate'] != '']
        
        # Select only TSCORE columns and metadata columns
        tscore_columns = [col for col in df.columns if 'TSCORE' in col.upper()]
        metadata_columns = ['survey_id', 'survey_name', 'participant_name']
        if 'submitdate' in df.columns:
            metadata_columns.append('submitdate')
        
        selected_columns = tscore_columns + metadata_columns
        available_columns = [col for col in selected_columns if col in df.columns]
        
        df = df[available_columns]
        
        # Convert DataFrame to records
        survey_records = df.to_dict('records')
        
        return survey_records
        
    except Exception as e:
        return {"error": str(e)}
    finally:
        if key:
            release_session_key(key)

def run_export_mode():
    """Run the original export functionality"""
    logging.info("Starting LimeSurvey data export script.")
    key = None
    try:
        key = get_session_key()
        
        # Create token to name mapping
        token_mapping = create_token_name_mapping(key)
        logging.info(f"Token mapping created with {len(token_mapping)} participants.")
        
        # Export survey responses
        data = export_responses(key)
        
        # Process CSV to add participant names
        logging.info("Processing CSV to add participant names...")
        csv_data = data.decode('utf-8')
        df = pd.read_csv(io.StringIO(csv_data), delimiter=";")

        # Add participant name column
        if 'token' in df.columns:
            df['participant_name'] = df['token'].map(token_mapping).fillna('Unknown')
            logging.info("Added participant_name column to CSV")
        else:
            logging.warning("No 'token' column found in CSV data")
        
        # Save the enhanced CSV
        logging.info(f"Saving enhanced CSV to {OUTPUT_FILE}...")
        df.to_csv(OUTPUT_FILE, index=False)
        logging.info("Export complete with participant names.")
        
    except Exception as e:
        logging.error(f"An error occurred: {e}")
    finally:
        if key:
            release_session_key(key)
            logging.info("Session key released.")
        logging.info("Script finished.")

def run_grafana_mode():
    """Run the FastAPI server for Grafana integration"""
    logging.info("Starting Grafana integration server on port 8080...")
    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="info")

# Main execution
if __name__ == "__main__":    
    run_grafana_mode()
