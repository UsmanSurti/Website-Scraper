import requests
import re
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, urldefrag
from flask import Flask, render_template, request, jsonify
from collections import deque
import time

# --- NEW: Imports for Selenium (Headless Browser) ---
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager
# --- NEW: Imports for Explicit Waits ---
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# --- Flask App Setup ---
app = Flask(__name__, template_folder='.')

# --- REGEX PATTERNS ---
EMAIL_REGEX = r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
PHONE_REGEX = r"(\+?\d{1,4}?[\s\-\.(]*)?(\(?\d{2,4}\)?[\s\-\.)]*)?[\d\s\-\.]{9,20}"
# Keys are CAPITALIZED to match index.html
SOCIAL_PATTERNS = {
    'Facebook': r'href=["\'](https?:\/\/(?:www\.)?facebook\.com\/[^"\']+)["\']',
    'Twitter': r'href=["\'](https?:\/\/(?:www\.)?twitter\.com\/(?![Ss]hare)[a-zA-Z0-9_]{1,15}[^"\']*)["\']',
    'LinkedIn': r'href=["\'](https?:\/\/(?:www\.)?linkedin\.com\/(?:in|company)\/[^"\']+)["\']',
    'Instagram': r'href=["\'](https?:\/\/(?:www\.)?instagram\.com\/[^"\']+)["\']',
    'Youtube': r'href=["\'](https?:\/\/(?:www\.)?youtube\.com\/(?:user|c|channel)\/[^"\']+)["\']',
    'Pinterest': r'href=["\'](https?:\/\/(?:www\.)?pinterest\.com\/[^"\']+)["\']',
    'Tiktok': r'href=["\'](https?:\/\/(?:www\.)?tiktok\.com\/@[^"\']+)["\']',
    'Whatsapp': r'href=["\'](https?:\/\/(?:wa\.me\/\d+|api\.whatsapp\.com\/send\?phone=\d+)[^"\']*)["\']',
    'Telegram': r'href=["\'](https?:\/\/t\.me\/[^"\']+)["\']',
    'Skype': r'href=["\'](skype:[^"\']+)["\']',
    'Snapchat': r'href=["\'](https?:\/\/(?:www\.)?snapchat\.com\/add\/[^"\']+)["\']',
}

# --- NEW: Selenium WebDriver Setup ---
# We initialize the browser once globally to make it fast
print("Setting up Selenium WebDriver...")
chrome_options = Options()
chrome_options.add_argument("--headless")
chrome_options.add_argument("--no-sandbox")
chrome_options.add_argument("--disable-dev-shm-usage")
chrome_options.add_argument("--log-level=3")
chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36")
try:
    driver_service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=driver_service, options=chrome_options)
    driver.set_page_load_timeout(20)
    print("WebDriver initialized successfully.")
except Exception as e:
    print(f"CRITICAL ERROR: Failed to initialize Selenium WebDriver: {e}")
    print("Please ensure Google Chrome is installed on this system.")
    driver = None

# --- Helper Functions ---

def clean_phone(phone_str):
    """Cleans and validates a phone number string."""
    digits_and_plus = re.sub(r"[^\d+]", "", phone_str)
    if 9 <= len(digits_and_plus) <= 16:
        return phone_str.strip()
    return None

def fetch_page_with_selenium(url):
    """Fetches page source *after* JavaScript has run."""
    if not driver:
        raise Exception("WebDriver is not initialized.")
    
    driver.get(url)
    
    # --- NEW: Explicit wait ---
    # Wait up to 10 seconds for the body tag to be present
    wait = WebDriverWait(driver, 10)
    wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    # Short sleep for any very slow JS scripts
    time.sleep(1.5) 
    
    html_source = driver.page_source
    # --- NEW: Get VISIBLE text from the page to beat obfuscation ---
    visible_text = driver.find_element(By.TAG_NAME, 'body').text
    soup = BeautifulSoup(html_source, 'html.parser')
    final_url = driver.current_url
    
    # Return HTML source, visible text, soup object, and the final URL
    return soup, html_source, visible_text, final_url

def extract_data_from_page(soup, html_source, visible_text):
    """Extracts contacts and social links from a given soup and text."""
    data = {
        'Emails': set(),
        'Phones': set(),
        'Socials': {key: set() for key in SOCIAL_PATTERNS.keys()}
    }
    
    # --- Find Emails ---
    for a in soup.find_all('a', href=True):
        if a['href'].startswith('mailto:'):
            email = a['href'][7:].split('?')[0]
            if email: data['Emails'].add(email.lower())
    
    # --- NEW: Search both HTML source and VISIBLE text for emails ---
    found_emails_html = re.findall(EMAIL_REGEX, html_source)
    found_emails_text = re.findall(EMAIL_REGEX, visible_text) # This will find obfuscated emails
    for email in found_emails_html + found_emails_text:
        if not email.endswith(('.png', '.jpg', '.gif')):
            data['Emails'].add(email.lower())

    # --- Find Phones ---
    for a in soup.find_all('a', href=True):
        if a['href'].startswith('tel:'):
            phone = clean_phone(a['href'][4:])
            if phone: data['Phones'].add(phone)

    # --- NEW: Search both HTML source and VISIBLE text for phones ---
    found_phones_html = re.findall(PHONE_REGEX, html_source)
    found_phones_text = re.findall(PHONE_REGEX, visible_text)
    for match in found_phones_html + found_phones_text:
        phone_str = "".join(match) if isinstance(match, tuple) else match
        cleaned = clean_phone(phone_str)
        if cleaned:
            data['Phones'].add(cleaned)

    # --- Find Social Links (from HTML source is best) ---
    for social_key, pattern in SOCIAL_PATTERNS.items():
        matches = re.finditer(pattern, html_source, re.I)
        for match in matches:
            full_link = match.group(1) 
            data['Socials'][social_key].add(full_link) 
                
    return data

def find_internal_links(soup, base_url):
    """Finds all unique internal links on a page."""
    links = set()
    base_domain = urlparse(base_url).netloc
    
    for a in soup.find_all('a', href=True):
        href = a['href']
        if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')) or re.search(r'\.(pdf|jpg|png|zip|mp4)$', href, re.I):
            continue
        
        full_url = urljoin(base_url, href)
        full_url, _ = urldefrag(full_url)
        
        if urlparse(full_url).netloc == base_domain:
            links.add(full_url)
            
    return links

# --- Main Scraping Function (NEW SMART CRAWLER) ---
def scrape_website(url):
    """
    Crawls a website (smartly) to find details.
    """
    
    # --- Data structure (Keys are CAPITALIZED to match index.html) ---
    final_data = {
        'Website': url, 
        'Title': "",
        'Emails': set(),
        'Phones': set(),
        'About Page': "N/A", 
        'Contact Page': "N/A", 
        'Facebook': set(), 'Instagram': set(), 'LinkedIn': set(), 
        'Tiktok': set(), 'Youtube': set(), 'Whatsapp': set(),
        'Telegram': set(), 'Pinterest': set(), 'Twitter': set(),
        'Skype': set(), 'Snapchat': set(),
        'Status': 'Processing'
    }
    
    if not driver:
        return {'Website': url, 'Title': 'Server Error: WebDriver not initialized', 'Status': 'Error', 'Emails': [], 'Phones': [], 'About Page': "N/A", 'Contact Page': "N/A", 'Facebook': [], 'Instagram': [], 'LinkedIn': [], 'Tiktok': [], 'Youtube': [], 'Whatsapp': [], 'Telegram': [], 'Pinterest': [], 'Twitter': [], 'Skype': [], 'Snapchat': []}

    # --- Crawler Setup ---
    pages_to_scrape = deque() 
    priority_pages = deque()  
    visited_urls = set()      
    MAX_PAGES_TO_SCRAPE = 15  # Limit to 15 pages total
    pages_scraped = 0
    
    try:
        # --- 1. Start with the Main Page ---
        if not url.startswith(('http://', 'https://')):
            url = 'https://' + url
        
        print(f"[INFO] Scraping ({pages_scraped+1}/{MAX_PAGES_TO_SCRAPE}): {url}")
        soup, html_source, visible_text, final_url = fetch_page_with_selenium(url)
        pages_scraped += 1
        visited_urls.add(url)
        visited_urls.add(final_url)

        final_data['Website'] = final_url
        final_data['Title'] = (soup.title.string.strip() if soup.title and soup.title.string else "No Title Found")
        
        # --- Extract data from Main Page ---
        page_data = extract_data_from_page(soup, html_source, visible_text)
        final_data['Emails'].update(page_data['Emails'])
        final_data['Phones'].update(page_data['Phones'])
        for social, links in page_data['Socials'].items():
            final_data[social].update(links)

        # --- Check if homepage data is enough (Aapka Request) ---
        has_email = bool(final_data['Emails'])
        has_phone = bool(final_data['Phones'])
        has_social = any(final_data[s] for s in SOCIAL_PATTERNS.keys())

        if has_email and has_phone and has_social:
            print(f"[INFO] All data found on homepage for {final_url}. Stopping crawl.")
            final_data['Status'] = 'Success'
        else:
            # --- Find and Prioritize Links ---
            new_links = find_internal_links(soup, final_url)
            for link in new_links:
                if link not in visited_urls:
                    if re.search(r'contact', link, re.I):
                        priority_pages.append(link) 
                        if final_data['Contact Page'] == "N/A":
                            final_data['Contact Page'] = link
                    elif re.search(r'about', link, re.I):
                        priority_pages.append(link) 
                        if final_data['About Page'] == "N/A":
                            final_data['About Page'] = link
                    else:
                        pages_to_scrape.append(link) 
                    visited_urls.add(link)

            # --- 2. Crawl Loop (Priority first, then others) ---
            crawl_queue = priority_pages + pages_to_scrape
            
            while crawl_queue and pages_scraped < MAX_PAGES_TO_SCRAPE:
                current_url = crawl_queue.popleft()
                if current_url in visited_urls and pages_scraped > 0: 
                   continue

                pages_scraped += 1
                visited_urls.add(current_url)

                try:
                    print(f"[INFO] Scraping ({pages_scraped}/{MAX_PAGES_TO_SCRAPE}): {current_url}")
                    soup, html_source, visible_text, _ = fetch_page_with_selenium(current_url)

                    page_data = extract_data_from_page(soup, html_source, visible_text)
                    final_data['Emails'].update(page_data['Emails'])
                    final_data['Phones'].update(page_data['Phones'])
                    for social, links in page_data['Socials'].items():
                        final_data[social].update(links)
                            
                except Exception as e:
                    print(f"[WARN] Failed to scrape sub-page {current_url}: {e}")
            
            # --- 3. Finalize Status ---
            has_email = bool(final_data['Emails'])
            has_phone = bool(final_data['Phones'])
            has_social = any(final_data[s] for s in SOCIAL_PATTERNS.keys())
            
            if not has_email and not has_phone and not has_social:
                final_data['Status'] = "N/A (No Data)"
            else:
                final_data['Status'] = 'Success'
        
        # --- Convert all sets to lists for JSON ---
        for key, value in final_data.items():
            if isinstance(value, set):
                final_data[key] = list(value)
                
        print(f"[SUCCESS] Completed crawl for: {final_data['Website']}.")
        return final_data

    except Exception as e:
        error_msg = f"Scraping Error: {type(e).__name__}"
        print(f"[ FAILED ] Unexpected error on {url}: {e}")
        return {'Website': url, 'Title': error_msg, 'Status': 'Error', 'Emails': [], 'Phones': [], 'About Page': "N/A", 'Contact Page': "N/A", 'Facebook': [], 'Instagram': [], 'LinkedIn': [], 'Tiktok': [], 'Youtube': [], 'Whatsapp': [], 'Telegram': [], 'Pinterest': [], 'Twitter': [], 'Skype': [], 'Snapchat': []}

# --- FLASK API ROUTES ---

@app.route('/')
def index():
    """Serves the main HTML page."""
    return render_template('index.html')

@app.route('/api/scrape', methods=['POST'])
def api_scrape():
    """API endpoint to handle scraping requests for ONE URL at a time."""
    data = request.json
    urls = data.get('urls', [])
    if not urls or len(urls) == 0:
        return jsonify({"error": "No URL provided"}), 400

    url_to_scrape = urls[0]
    result = scrape_website(url_to_scrape)
    return jsonify(result)

# --- Start the Server ---
if __name__ == '__main__':
    print("==========================================================")
    print("Selenium Smart Crawler Server (v-FINAL) Started...")
    print("Open this in your browser: http://127.0.0.1:8000")
    print("Press CTRL+C in this terminal to stop.")
    print("==========================================================")
    app.run(host='0.0.0.0', port=8000, debug=False)