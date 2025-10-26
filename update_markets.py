import time
import pandas as pd
import os
from data_updater.trading_utils import get_clob_client
from data_updater.google_utils import get_spreadsheet
from data_updater.find_markets import get_sel_df, get_all_markets, get_all_results, get_markets, add_volatility_to_df
from gspread_dataframe import set_with_dataframe
from gspread.exceptions import WorksheetNotFound
import traceback

def get_or_create_worksheet(spreadsheet, title):
    """Get worksheet by title, create it if it doesn't exist"""
    try:
        return spreadsheet.worksheet(title)
    except WorksheetNotFound:
        print(f"Worksheet '{title}' not found, creating it...")
        return spreadsheet.add_worksheet(title=title, rows=1000, cols=30)

# Check if we have credentials for writing to sheets
has_credentials = os.path.exists('credentials.json')

if not has_credentials:
    print("="*80)
    print("WARNING: No credentials.json found!")
    print("This script needs Google Sheets credentials to write market data.")
    print("")
    print("To set up:")
    print("1. Go to https://console.cloud.google.com/")
    print("2. Create a project and enable Google Sheets API")
    print("3. Create a Service Account and download credentials.json")
    print("4. Place credentials.json in this directory")
    print("5. Share your Google Sheet with the service account email")
    print("="*80)
    print("")
    
    # Ask user if they want to continue in demo mode
    response = input("Continue in DEMO mode (won't save to sheets)? [y/N]: ").lower()
    if response != 'y':
        print("Exiting. Set up credentials first.")
        exit(1)
    
    print("\nRunning in DEMO mode - will fetch and display data but not save to sheets\n")
    spreadsheet = None
    wk_all = None
    wk_vol = None
    sel_df = pd.DataFrame()
else:
    # Initialize global variables with credentials
    spreadsheet = get_spreadsheet()
    wk_all = get_or_create_worksheet(spreadsheet, "All Markets")
    wk_vol = get_or_create_worksheet(spreadsheet, "Volatility Markets")
    sel_df = get_sel_df(spreadsheet, "Selected Markets")

client = get_clob_client()

def update_sheet(data, worksheet):
    all_values = worksheet.get_all_values()
    existing_num_rows = len(all_values)
    existing_num_cols = len(all_values[0]) if all_values else 0

    num_rows, num_cols = data.shape
    max_rows = max(num_rows, existing_num_rows)
    max_cols = max(num_cols, existing_num_cols)

    # Create a DataFrame with the maximum size and fill it with empty strings
    padded_data = pd.DataFrame('', index=range(max_rows), columns=range(max_cols))

    # Update the padded DataFrame with the original data and its columns
    padded_data.iloc[:num_rows, :num_cols] = data.values
    padded_data.columns = list(data.columns) + [''] * (max_cols - num_cols)

    # Update the sheet with the padded DataFrame, including column headers
    set_with_dataframe(worksheet, padded_data, include_index=False, include_column_header=True, resize=True)

def sort_df(df):
    # Calculate the mean and standard deviation for each column
    mean_gm = df['gm_reward_per_100'].mean()
    std_gm = df['gm_reward_per_100'].std()
    
    mean_volatility = df['volatility_sum'].mean()
    std_volatility = df['volatility_sum'].std()
    
    # Standardize the columns
    df['std_gm_reward_per_100'] = (df['gm_reward_per_100'] - mean_gm) / std_gm
    df['std_volatility_sum'] = (df['volatility_sum'] - mean_volatility) / std_volatility
    
    # Define a custom scoring function for best_bid and best_ask
    def proximity_score(value):
        if 0.1 <= value <= 0.25:
            return (0.25 - value) / 0.15
        elif 0.75 <= value <= 0.9:
            return (value - 0.75) / 0.15
        else:
            return 0
    
    df['bid_score'] = df['best_bid'].apply(proximity_score)
    df['ask_score'] = df['best_ask'].apply(proximity_score)
    
    # Create a composite score (higher is better for rewards, lower is better for volatility, with proximity scores)
    df['composite_score'] = (
        df['std_gm_reward_per_100'] - 
        df['std_volatility_sum'] + 
        df['bid_score'] + 
        df['ask_score']
    )
    
    # Sort by the composite score in descending order
    sorted_df = df.sort_values(by='composite_score', ascending=False)
    
    # Drop the intermediate columns used for calculation
    sorted_df = sorted_df.drop(columns=['std_gm_reward_per_100', 'std_volatility_sum', 'bid_score', 'ask_score', 'composite_score'])
    
    return sorted_df

def fetch_and_process_data():
    global spreadsheet, client, wk_all, wk_vol, sel_df, has_credentials
    
    # Refresh client
    client = get_clob_client()
    
    if has_credentials:
        spreadsheet = get_spreadsheet()
        wk_all = get_or_create_worksheet(spreadsheet, "All Markets")
        wk_vol = get_or_create_worksheet(spreadsheet, "Volatility Markets")
        wk_full = get_or_create_worksheet(spreadsheet, "Full Markets")
        sel_df = get_sel_df(spreadsheet, "Selected Markets")
    else:
        wk_full = None


    all_df = get_all_markets(client)
    print(f"Got all Markets: {len(all_df)} total")
    
    # Limit to top 20 markets for testing
    print("Limiting to top 20 markets for testing...")
    all_df = all_df.head(20)
    
    all_results = get_all_results(all_df, client)
    print("Got all Results")
    m_data, all_markets = get_markets(all_results, sel_df, maker_reward=0.75)
    print("Got all orderbook")

    print(f'{pd.to_datetime("now")}: Fetched all markets data of length {len(all_markets)}.')
    new_df = add_volatility_to_df(all_markets)
    new_df['volatility_sum'] =  new_df['24_hour'] + new_df['7_day'] + new_df['14_day']
    
    new_df = new_df.sort_values('volatility_sum', ascending=True)
    new_df['volatilty/reward'] = ((new_df['gm_reward_per_100'] / new_df['volatility_sum']).round(2)).astype(str)

    new_df = new_df[['question', 'answer1', 'answer2', 'spread', 'rewards_daily_rate', 'gm_reward_per_100', 'sm_reward_per_100', 'bid_reward_per_100', 'ask_reward_per_100',  'volatility_sum', 'volatilty/reward', 'min_size', '1_hour', '3_hour', '6_hour', '12_hour', '24_hour', '7_day', '30_day',  
                     'best_bid', 'best_ask', 'volatility_price', 'max_spread', 'tick_size',  
                     'neg_risk',  'market_slug', 'token1', 'token2', 'condition_id']]

    
    volatility_df = new_df.copy()
    volatility_df = volatility_df[new_df['volatility_sum'] < 20]
    # volatility_df = sort_df(volatility_df)
    volatility_df = volatility_df.sort_values('gm_reward_per_100', ascending=False)
   
    new_df = new_df.sort_values('gm_reward_per_100', ascending=False)
    

    print(f'{pd.to_datetime("now")}: Fetched select market of length {len(new_df)}.')

    if has_credentials:
        print("\nUpdating Google Sheets...")
        update_sheet(new_df, wk_all)
        update_sheet(volatility_df, wk_vol)
        update_sheet(m_data, wk_full)
        print("✓ Google Sheets updated successfully!")
    else:
        # Save to CSV in demo mode
        print("\n" + "="*80)
        print("DEMO MODE: Saving to CSV files instead of Google Sheets")
        print("="*80)
        new_df.to_csv('all_markets.csv', index=False)
        volatility_df.to_csv('volatility_markets.csv', index=False)
        m_data.to_csv('full_markets.csv', index=False)
        print("✓ Saved to:")
        print("  - all_markets.csv")
        print("  - volatility_markets.csv")
        print("  - full_markets.csv")
        
        # Display top markets
        print("\n" + "="*80)
        print("TOP 10 MARKETS BY MAKER REWARDS")
        print("="*80)
        pd.set_option('display.max_columns', None)
        pd.set_option('display.max_colwidth', 50)
        pd.set_option('display.width', None)
        display_cols = ['question', 'gm_reward_per_100', 'spread', 'volatility_sum', 'best_bid', 'best_ask']
        print(volatility_df[display_cols].head(10).to_string(index=False))
        print("="*80)

if __name__ == "__main__":
    while True:
        try:
            fetch_and_process_data()
            time.sleep(60 * 60)  # Sleep for an hour
        except Exception as e:
            traceback.print_exc()
            print(str(e))
