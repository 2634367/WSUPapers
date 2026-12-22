// /go: the paste box, and what a shared paper passes through for someone
// signed in.
//
// The server only sends this page for a link when there is something to do
// first: save the paper, or say that no link was found. Signed out, a link
// that works never gets here (it is a redirect). Opening the paper matters more
// than saving it, so any trouble saving, or a slow answer, opens it all the same.
const Go = {
  // How long saving may hold up the paper.
  patience: 1500,

  async init() {
    const shared = this.shared();
    const given = shared.url || shared.text || shared.title;
    const words = I18n.load().catch( () => {} ).then( () => I18n.apply() );
    if ( !given ) {
      await words;
      this.showForm( "" , false );
      return;
    }
    if ( new URLSearchParams( window.location.search ).get( "direct" ) !== "1" ) {
      Dom.show( Dom.get( "go-opening" ) , true );
      const where = await this.save( shared );
      if ( where ) {
        window.location.replace( where );
        return;
      }
      Dom.show( Dom.get( "go-opening" ) , false );
    }
    await words;
    this.showForm( given , true );
  },

  // What was shared, read as the server reads it (_shared in routes/papers.py):
  // an address put after url= without encoding runs to the end.
  shared() {
    const raw = window.location.search.replace( /^\?/ , "" );
    if ( /^url=https?:\/\//i.test( raw ) ) return { url: raw.slice( 4 ) , text: "" , title: "" };
    const query = new URLSearchParams( raw );
    return { url: query.get( "url" ) || "" , text: query.get( "text" ) || "" , title: query.get( "title" ) || "" };
  },

  // Where to go next, or "" when there is no paper link in what was shared.
  save( shared ) {
    const direct = "/go?" + new URLSearchParams( { direct: "1" , ...shared } );
    const slow = new Promise( ( resolve ) => window.setTimeout( () => resolve( direct ) , this.patience ) );
    return Promise.race( [ slow , this.send( shared ).catch( () => direct ) ] );
  },

  async send( shared ) {
    const me = await fetch( "/api/me" , { credentials: "same-origin" } );
    // Signed out, a link that works would have been a redirect.
    if ( me.status === 401 ) return "";
    if ( !me.ok ) throw new Error( String( me.status ) );
    const token = ( await me.json() ).csrf_token;
    const saved = await fetch( "/api/papers" , {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify( { ...shared , csrf_token: token } ),
      // Finishes even when the paper has been opened meanwhile.
      keepalive: true,
    } );
    if ( saved.status === 400 ) return "";
    if ( !saved.ok ) throw new Error( String( saved.status ) );
    return ( await saved.json() ).open_url;
  },

  showForm( value , notFound ) {
    const input = Dom.get( "go-input" );
    input.value = value;
    if ( notFound ) {
      Dom.text( Dom.get( "go-message" ) , I18n.get( "go.not_found" ) );
      Dom.show( Dom.get( "go-message" ) , true );
    }
    // A plain address change and no form post: form-action 'self' would stop
    // the redirect to the library.
    Dom.get( "go-form" ).addEventListener( "submit" , ( event ) => {
      event.preventDefault();
      if ( input.value.trim() ) window.location.assign( "/go?url=" + encodeURIComponent( input.value.trim() ) );
    } );
    Dom.get( "go-original" ).addEventListener( "click" , () => this.openOriginal( input.value.trim() ) );
    Dom.text( Dom.get( "go-address" ) , window.location.origin + "/go?url=" );
    Dom.get( "go-address-copy" ).addEventListener( "click" , () => Dom.copy( Dom.get( "go-address" ) ) );
    const agent = window.navigator.userAgent;
    Dom.get( "go-android" ).open = /Android/i.test( agent ) && !window.matchMedia( "(display-mode: standalone)" ).matches;
    Dom.get( "go-iphone" ).open = /iPhone|iPad/i.test( agent );
    Dom.show( Dom.get( "go-page" ) , true );
  },

  // Without the library, for a site it does not cover.
  openOriginal( value ) {
    const address = value.match( /https?:\/\/[^\s<>"]+/i );
    const doi = value.match( /10\.\d{4,9}\/\S+/ );
    if ( address ) window.location.assign( address[ 0 ] );
    else if ( doi ) window.location.assign( "https://doi.org/" + encodeURI( doi[ 0 ] ) );
    else Dom.get( "go-form" ).reportValidity();
  },
};

Go.init();
