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
    this.wire();
    if ( !given ) {
      await words;
      this.showForm( "" , false );
      return;
    }
    if ( new URLSearchParams( window.location.search ).get( "direct" ) !== "1" ) {
      Dom.show( Dom.get( "go-opening" ) , true );
      const where = await this.save( shared );
      if ( where && !Dom.homeScreen() ) {
        window.location.replace( where );
        return;
      }
      if ( where ) {
        // Safari takes the paper and this page stays behind, so it must not
        // be left saying that the paper is opening.
        window.location.assign( Dom.safari( where ) );
        Dom.show( Dom.get( "go-opening" ) , false );
        await words;
        this.showForm( "" , false );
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
    // Signed out, a link that works would have been a redirect, except from the
    // Home Screen app's own box, which asks here first.
    if ( me.status === 401 ) return Dom.homeScreen() ? "/go?" + new URLSearchParams( shared ) : "";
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
    Dom.show( Dom.get( "go-page" ) , true );
  },

  wire() {
    const input = Dom.get( "go-input" );
    // A plain address change and no form post: form-action 'self' would stop
    // the redirect to the library.
    Dom.get( "go-form" ).addEventListener( "submit" , ( event ) => {
      event.preventDefault();
      const value = input.value.trim();
      if ( !value ) return;
      if ( Dom.homeScreen() ) this.openInSafari( value );
      else window.location.assign( "/go?url=" + encodeURIComponent( value ) );
    } );
    Dom.get( "go-original" ).addEventListener( "click" , () => this.openOriginal( input.value.trim() ) );
    Dom.get( "go-address-copy" ).addEventListener( "click" , () => Dom.copy( Dom.get( "go-address" ) ) );
    // Written for Safari, so that iOS does not give the paper to the app on
    // the Home Screen, which may open on its first page without it.
    Dom.text( Dom.get( "go-address" ) , Dom.safari( "/go?url=" ) );
    const agent = window.navigator.userAgent;
    Dom.get( "go-android" ).open = /Android/i.test( agent ) && !window.matchMedia( "(display-mode: standalone)" ).matches;
    Dom.get( "go-iphone" ).open = /iPhone|iPad/i.test( agent );
  },

  // The Home Screen app saves the paper itself, since Safari may not be signed
  // in, and then hands it over.
  async openInSafari( value ) {
    Dom.show( Dom.get( "go-message" ) , false );
    const where = await this.save( { url: value , text: "" , title: "" } );
    if ( where ) window.location.assign( Dom.safari( where ) );
    else this.showForm( value , true );
  },

  // Without the library, for a site it does not cover.
  openOriginal( value ) {
    const address = value.match( /https?:\/\/[^\s<>"]+/i );
    const doi = value.match( /10\.\d{4,9}\/\S+/ );
    const where = address ? address[ 0 ] : doi ? "https://doi.org/" + encodeURI( doi[ 0 ] ) : "";
    if ( where ) window.location.assign( Dom.homeScreen() ? Dom.safari( where ) : where );
    else Dom.get( "go-form" ).reportValidity();
  },
};

Go.init();
